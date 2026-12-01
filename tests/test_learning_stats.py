"""Tests del panel «Aprendizaje»: cálculos puros (learning_stats.py) y la
consulta agregada real (db.learning_daily_counts) sobre filas sintéticas.

Ninguna fila tiene contenido real; los message_id se fabrican con el mismo
snowflake de Discord que usa el código."""

import asyncio
import pathlib
import re
from datetime import date, datetime, timedelta, timezone

import learning_stats as ls
import pgdb  # noqa: F401
import pg_support
import pytest

import db

GUILD = 4242
EPOCH_MS = 1420070400000


def snowflake_at(dt: datetime) -> int:
    """message_id de Discord cuya fecha de publicación es `dt` (UTC)."""
    ms = int(dt.replace(tzinfo=timezone.utc).timestamp() * 1000) - EPOCH_MS
    return ms << 22


# ─── cálculos puros ───────────────────────────────────────────────────────────


def test_snowflake_roundtrip_matches_discord_epoch():
    dt = datetime(2026, 7, 3, 23, 54, 39)
    assert ls.message_created_ms(snowflake_at(dt)) == int(
        dt.replace(tzinfo=timezone.utc).timestamp() * 1000
    )


def test_organic_vs_bulk_threshold():
    published = datetime(2026, 11, 1, 12, 0, 0)
    mid = snowflake_at(published)
    assert ls.is_organic(
        ls.learning_lag_seconds(published + timedelta(seconds=30), mid)
    )
    assert ls.is_organic(
        ls.learning_lag_seconds(published + timedelta(seconds=300), mid)
    )
    assert not ls.is_organic(
        ls.learning_lag_seconds(published + timedelta(seconds=301), mid)
    )
    # Sin id de mensaje no se puede clasificar: nunca cuenta como orgánico.
    assert ls.learning_lag_seconds(published, None) is None
    assert not ls.is_organic(None)


def test_no_activity_projection_expires_exactly_at_retention():
    today = date(2026, 11, 18)
    # 60 mensajes aprendidos ayer: caducan dentro de 29 días (ayer + 30).
    daily = {today - timedelta(days=1): 60}
    assert ls.days_until_below(daily, today, 0.0, threshold=50, retention=30) == 30


def test_below_threshold_now_returns_zero():
    today = date(2026, 11, 18)
    assert ls.days_until_below({today: 10}, today, 0.0) == 0


def test_steady_activity_keeps_corpus_above_threshold():
    today = date(2026, 11, 18)
    # 60 almacenados que caducan dentro de un día + tasa 2/día: en todo el
    # horizonte nunca bajan de 50 (el estado estable es 2 * 30 = 60).
    daily = {today - timedelta(days=1): 60}
    assert ls.days_until_below(daily, today, 2.0, threshold=50, retention=30) is None
    # Sin nueva actividad, ese mismo corpus sí cae por debajo del umbral.
    assert ls.days_until_below(daily, today, 0.0, threshold=50, retention=30) == 30


def test_projection_not_reliable_with_short_history():
    today = date(2026, 11, 18)
    daily = {today - timedelta(days=3): 80}
    organic = {today - timedelta(days=d): 5 for d in range(3)}
    proj = ls.build_projection(daily, organic, today)
    assert proj["reliable"] is False
    assert proj["reason"] == "historial_corto"
    assert proj["with_activity"] is None
    # La proyección sin actividad es exacta, así que sí se muestra.
    assert proj["no_activity"] is not None


def test_projection_hidden_when_below_threshold():
    today = date(2026, 11, 18)
    proj = ls.build_projection({today: 5}, {today: 5}, today)
    assert proj["no_activity"] is None
    assert proj["with_activity"] is None


def test_projection_reliable_with_history_and_organic_volume():
    today = date(2026, 11, 18)
    first = today - timedelta(days=40)
    daily = {first: 100, today: 10}
    organic = {today - timedelta(days=d): 3 for d in range(14)}
    proj = ls.build_projection(daily, organic, today)
    assert proj["reliable"] is True
    assert proj["organic_rate_per_day"] == pytest.approx(3.0)
    assert proj["with_activity"]["steady_state"] == pytest.approx(90.0)


def test_expiry_schedule_counts_rows_by_learning_day():
    today = date(2026, 11, 18)
    daily = {today - timedelta(days=30): 7, today - timedelta(days=29): 3}
    sched = ls.expiry_schedule(daily, today, days=3)
    assert sched == [
        {"day": "2026-11-18", "count": 7},
        {"day": "2026-11-19", "count": 3},
        {"day": "2026-11-20", "count": 0},
    ]


def test_threshold_constant_mirrors_generation_guard():
    """Si alguien cambia el umbral de generation.py sin tocar learning_stats,
    el panel mostraría una barra falsa: este test lo detecta."""
    src = (pathlib.Path(__file__).parent.parent / "src" / "generation.py").read_text(
        encoding="utf-8"
    )
    m = re.search(r"if len\(corpus\) < (\d+):", src)
    assert m, "no encuentro el guardián de tamaño mínimo en generation.py"
    assert int(m.group(1)) == ls.MARKOV_MIN_CORPUS


# ─── consulta agregada sobre PostgreSQL ───────────────────────────────────────


@pytest.fixture
def memory_db(monkeypatch):
    conn = asyncio.run(pg_support.connect())
    monkeypatch.setattr(db, "_db", conn)
    yield conn
    asyncio.run(conn.close())


def _insert(conn, guild, channel, content, created_at, message_id):
    async def run():
        await conn.execute(
            "INSERT INTO corpus_messages (guild_id, channel_id, message_id, content, "
            "author_id, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (guild, channel, message_id, content, 1, created_at),
        )
        await conn.commit()

    asyncio.run(run())


def test_daily_counts_split_organic_bulk_and_unknown(memory_db):
    published = datetime(2026, 11, 17, 10, 0, 0)
    # Orgánico: aprendido 20 s después de publicarse.
    _insert(memory_db, GUILD, 1, "a", "2026-11-17 10:00:20", snowflake_at(published))
    # Carga de historial: publicado hace semanas, aprendido ayer.
    _insert(
        memory_db,
        GUILD,
        1,
        "b",
        "2026-11-17 11:00:00",
        snowflake_at(datetime(2026, 11, 1, 9, 0, 0)),
    )
    # Sin id de mensaje.
    _insert(memory_db, GUILD, 1, "c", "2026-11-17 12:00:00", None)
    # Otro servidor: no debe contar.
    _insert(
        memory_db, GUILD + 1, 1, "d", "2026-11-17 10:00:20", snowflake_at(published)
    )

    async def run():
        return await db.learning_daily_counts(
            GUILD, "2026-10-19 00:00:00", ls.ORGANIC_LAG_SECONDS * 1000
        )

    rows = asyncio.run(run())
    assert rows == [
        {"day": "2026-11-17", "total": 3, "unknown_id": 1, "organic": 1},
    ]


def test_first_created_at_for_guild(memory_db):
    _insert(
        memory_db,
        GUILD,
        1,
        "x",
        "2026-10-25 10:03:47",
        snowflake_at(datetime(2026, 10, 25, 10, 3, 40)),
    )
    _insert(
        memory_db,
        GUILD,
        1,
        "y",
        "2026-11-01 08:00:00",
        snowflake_at(datetime(2026, 11, 1, 7, 59, 59)),
    )

    async def run():
        return (
            await db.learning_first_created_at(GUILD),
            await db.learning_first_created_at(GUILD + 99),
        )

    first, other = asyncio.run(run())
    assert first == "2026-10-25 10:03:47"
    assert other is None
