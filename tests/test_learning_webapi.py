"""Tests de GET /api/server/{guild_id}/learning (panel «Aprendizaje»).

El endpoint solo debe devolver agregados: nada de contenido, autores ni
datos de derechos de privacidad."""

import asyncio
import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pgdb  # noqa: F401
import pg_support
import pytest

import db
import learning_stats
import webapi

_GUILD = 555000111
_CH_ON = 7001
_CH_IGNORED = 7002
_CH_NSFW = 7003


class FakeRequest:
    def __init__(self):
        self.match_info = {"guild_id": str(_GUILD)}
        self.query = {}
        self.headers = {}
        self.remote = "127.0.0.1"
        self.app = {}


def _guild():
    chans = [
        SimpleNamespace(id=_CH_ON, name="general", is_nsfw=lambda: False),
        SimpleNamespace(id=_CH_IGNORED, name="silencio", is_nsfw=lambda: False),
        SimpleNamespace(id=_CH_NSFW, name="adultos", is_nsfw=lambda: True),
    ]
    by_id = {c.id: c for c in chans}
    return SimpleNamespace(text_channels=chans, get_channel=lambda cid: by_id.get(cid))


@pytest.fixture
def memory_db(monkeypatch):
    conn = asyncio.run(_open_memory_db())
    monkeypatch.setattr(db, "_db", conn)
    yield conn
    asyncio.run(conn.close())


async def _open_memory_db() -> pgdb.Database:
    return await pg_support.connect()


@pytest.fixture(autouse=True)
def access(monkeypatch):
    async def fake_get_session(request):
        return {"user_id": "42"}

    async def fake_check_guild_access(request, guild_id):
        return None

    monkeypatch.setattr(webapi, "get_session", fake_get_session)
    monkeypatch.setattr(webapi, "check_guild_access", fake_check_guild_access)
    monkeypatch.setattr(webapi, "_bot_guild", lambda request, guild_id: _guild())


def _insert_learned(conn, channel, created_at, message_id, content="texto de prueba"):
    async def run():
        await conn.execute(
            "INSERT INTO corpus_messages (guild_id, channel_id, message_id, content, "
            "author_id, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (_GUILD, channel, message_id, content, 99, created_at),
        )
        await conn.commit()

    asyncio.run(run())


def _snowflake(dt: datetime) -> int:
    ms = int(dt.replace(tzinfo=timezone.utc).timestamp() * 1000) - 1420070400000
    return ms << 22


def _call(request=None):
    resp = asyncio.run(webapi._api_learning(request or FakeRequest()))
    return json.loads(resp.text)


def test_empty_guild_reports_missing_minimum(memory_db):
    body = _call()
    assert body["min_corpus"] == learning_stats.MARKOV_MIN_CORPUS
    assert body["corpus_total"] == 0
    assert body["markov_available"] is False
    assert body["missing"] == learning_stats.MARKOV_MIN_CORPUS
    assert body["projection"]["reliable"] is False
    assert body["projection"]["no_activity"] is None
    assert len(body["daily"]) == 14
    assert len(body["expiry"]) == 14


def test_channels_report_status_and_counts(memory_db):
    asyncio.run(db.add_corpus_channel(_GUILD, _CH_ON))
    asyncio.run(db.add_corpus_channel(_GUILD, _CH_IGNORED))
    asyncio.run(db.add_ignored_channel(_GUILD, _CH_IGNORED))
    asyncio.run(db.add_corpus_channel(_GUILD, _CH_NSFW))
    now = datetime.now(timezone.utc).replace(microsecond=0)
    _insert_learned(
        memory_db,
        _CH_ON,
        now.strftime("%Y-%m-%d %H:%M:%S"),
        _snowflake(now - timedelta(seconds=5)),
    )
    body = _call()
    by_id = {c["channel_id"]: c for c in body["channels"]}
    assert by_id[str(_CH_ON)]["status"] == "active"
    assert by_id[str(_CH_ON)]["count"] == 1
    assert by_id[str(_CH_IGNORED)]["status"] == "ignored"
    assert by_id[str(_CH_NSFW)]["status"] == "nsfw"


def test_response_has_only_aggregates(memory_db):
    now = datetime.now(timezone.utc).replace(microsecond=0)
    _insert_learned(
        memory_db,
        _CH_ON,
        now.strftime("%Y-%m-%d %H:%M:%S"),
        _snowflake(now),
        content="contenido secreto",
    )
    asyncio.run(db.add_corpus_channel(_GUILD, _CH_ON))
    raw = asyncio.run(webapi._api_learning(FakeRequest())).text
    assert "contenido secreto" not in raw
    body = json.loads(raw)
    banned = {"content", "author_id", "author_name", "messages", "requests", "user_id"}

    def keys(obj):
        if isinstance(obj, dict):
            for k, v in obj.items():
                yield k
                yield from keys(v)
        elif isinstance(obj, list):
            for v in obj:
                yield from keys(v)

    assert not banned & set(keys(body))


def test_daily_split_marks_bulk_loads(memory_db):
    now = datetime.now(timezone.utc).replace(microsecond=0)
    # Orgánico: publicado y aprendido en el mismo instante.
    _insert_learned(
        memory_db, _CH_ON, now.strftime("%Y-%m-%d %H:%M:%S"), _snowflake(now)
    )
    # Carga de historial: publicado hace 3 días, aprendido ahora.
    _insert_learned(
        memory_db,
        _CH_ON,
        now.strftime("%Y-%m-%d %H:%M:%S"),
        _snowflake(now - timedelta(days=3)),
    )
    body = _call()
    today = body["daily"][-1]
    assert today["day"] == now.date().isoformat()
    assert today["learned"] == 2
    assert today["organic"] == 1
    assert today["bulk"] == 1
