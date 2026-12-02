"""D3 (auditoría 2026-12-01): LearningConfirmView hereda de SafeView y conserva su comportamiento."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest

import db
import learning_notice
from learning_notice import LearningConfirmView
from utils import SafeView

_GUILD = 4242
_ADMIN = 7


@pytest.fixture
def memory_db():
    asyncio.run(db.init_db())

    async def _clean():
        conn = await db.get_db()
        async with db._db_lock:
            for t in ("corpus_allowed_channels", "audit_log"):
                await conn.execute(f"DELETE FROM {t}")
            await conn.commit()

    asyncio.run(_clean())
    yield


def _host():
    host = MagicMock()
    host.guild = SimpleNamespace(id=_GUILD)
    host.locale = "es"
    host.invoker_id = _ADMIN
    host.refresh = AsyncMock()
    return host


def _inter(uid=_ADMIN, manage=True):
    inter = MagicMock(spec=discord.Interaction)
    member = MagicMock(spec=discord.Member)
    member.id = uid
    member.display_name = "Admin"
    member.guild_permissions = SimpleNamespace(manage_guild=manage)
    inter.user = member
    inter.guild = SimpleNamespace(id=_GUILD)
    # is_done() es síncrono en discord.py: un AsyncMock lo volvería una corrutina (siempre truthy).
    inter.response = MagicMock()
    inter.response.is_done.return_value = False
    inter.response.send_message = AsyncMock()
    inter.response.edit_message = AsyncMock()
    inter.followup = AsyncMock()
    return inter


def test_hereda_de_safeview():
    assert issubclass(LearningConfirmView, SafeView)


def test_botones_y_enlaces_se_conservan():
    view = LearningConfirmView(_host(), [101], "settings")
    kinds = [(type(i).__name__, i.style, i.row) for i in view.children]
    assert [k[0] for k in kinds] == ["Button"] * 4
    assert kinds[0][1] == discord.ButtonStyle.success
    assert kinds[1][1] == discord.ButtonStyle.secondary
    assert kinds[2][1] == kinds[3][1] == discord.ButtonStyle.link
    assert view.timeout == 300


def test_solo_el_invocador_con_gestionar_servidor_puede_responder(memory_db):
    view = LearningConfirmView(_host(), [101], "settings")
    assert asyncio.run(view.interaction_check(_inter())) is True
    otro = _inter(uid=99)
    assert asyncio.run(view.interaction_check(otro)) is False
    otro.response.send_message.assert_awaited_once()
    sin_permiso = _inter(manage=False)
    assert asyncio.run(view.interaction_check(sin_permiso)) is False


def test_confirmar_activa_los_canales_y_deja_auditoria(memory_db):
    host = _host()
    view = LearningConfirmView(host, [101, 102], "setup")
    asyncio.run(view.children[0].callback(_inter()))
    assert asyncio.run(db.list_corpus_channels(_GUILD)) == [101, 102]
    host.refresh.assert_awaited_once()

    async def _audit():
        conn = await db.get_db()
        async with conn.execute(
            "SELECT action, detail FROM audit_log WHERE guild_id=? ORDER BY id",
            (_GUILD,),
        ) as c:
            return await c.fetchall()

    rows = asyncio.run(_audit())
    assert [r[0] for r in rows] == ["corpus.add", "corpus.add"]
    assert all(f"notice={learning_notice.NOTICE_VERSION}" in r[1] for r in rows)
    assert all("source=setup" in r[1] for r in rows)


def test_cancelar_no_guarda_nada(memory_db):
    host = _host()
    view = LearningConfirmView(host, [101], "settings")
    asyncio.run(view.children[1].callback(_inter()))
    assert asyncio.run(db.list_corpus_channels(_GUILD)) == []
    host.refresh.assert_awaited_once()


def test_un_error_al_confirmar_se_informa_al_usuario(memory_db, monkeypatch):
    """Antes (discord.ui.View pelado) el usuario se quedaba sin respuesta."""

    async def boom(*a, **k):
        raise RuntimeError("fallo sintetico")

    monkeypatch.setattr(learning_notice, "add_corpus_channel", boom)
    view = LearningConfirmView(_host(), [101], "settings")
    inter = _inter()
    item = view.children[0]
    asyncio.run(view._scheduled_task(item, inter))
    inter.response.send_message.assert_awaited_once()
    assert inter.response.send_message.call_args.kwargs.get("ephemeral") is True
    assert asyncio.run(db.list_corpus_channels(_GUILD)) == []
