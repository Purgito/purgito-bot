"""`dl` y `gif` en medio de un mensaje (src/inline_commands.py)."""

import asyncio
from types import SimpleNamespace

import discord
import pytest
from discord.ext import commands

import inline_commands
from inline_commands import find_invocation

LINK = "https://www.tiktok.com/@a/video/1"


def msg(content, *, attachments=(), reference=None, guild_id=None, bot=False):
    return SimpleNamespace(
        content=content,
        attachments=list(attachments),
        reference=reference,
        message_snapshots=[],
        guild=SimpleNamespace(id=guild_id) if guild_id else None,
        author=SimpleNamespace(bot=bot, id=5),
    )


def reply_to(content="", embeds=(), attachments=()):
    resolved = SimpleNamespace(
        content=content,
        embeds=list(embeds),
        attachments=list(attachments),
        components=[],
        message_snapshots=[],
    )
    return SimpleNamespace(resolved=resolved, message_id=1)


@pytest.mark.parametrize(
    "content, command",
    [
        (f"mira esto !dl {LINK}", "dl"),
        (f"mira esto\n!dl {LINK}", "dl"),
        (f"línea uno\n\nlínea dos purgito dl {LINK}", "dl"),
        (f"oye PURGITO dl {LINK}", "dl"),
        (f"{LINK} !dl", "dl"),
        (f"jaja !gif {LINK}", "gif"),
    ],
)
def test_detecta_el_comando_con_texto_antes(content, command):
    found = find_invocation(msg(content), "!")
    assert found.command == command
    assert found.url == LINK


def test_el_link_posterior_al_comando_manda():
    other = "https://x.com/u/status/2"
    assert find_invocation(msg(f"{other} mira !dl {LINK}"), "!").url == LINK


def test_respeta_el_prefijo_personalizado():
    assert find_invocation(msg(f"mira ?dl {LINK}"), "?").command == "dl"
    assert find_invocation(msg(f"mira !dl {LINK}"), "?") is None
    assert find_invocation(msg(f"mira $dl {LINK}"), "$").command == "dl"


@pytest.mark.parametrize(
    "content",
    [
        f"`!dl` {LINK}",
        f"```\n!dl {LINK}\n```",
        f"```\n!dl {LINK}",
        f"> !dl {LINK}",
        f">>> hola\n!dl {LINK}",
        f"hola!dl {LINK}",
        f"mira !dlx {LINK}",
        f"mira dl {LINK}",
        f"mira !DL {LINK}",
        "usa el comando !dl para bajar videos",
        "me gusta como purgito gif las cosas",
        "mira !dl https://purgito.app",
    ],
)
def test_no_se_activa_por_accidente(content):
    assert find_invocation(msg(content), "!") is None


def test_adjunto_alcanza_para_gif_pero_no_para_dl():
    attachment = SimpleNamespace()
    assert find_invocation(msg("mira !gif", attachments=[attachment]), "!").url is None
    assert find_invocation(msg("mira !dl", attachments=[attachment]), "!") is None


def test_respuesta_con_o_sin_nada_que_procesar():
    with_link = reply_to(content=LINK)
    plain = reply_to(content="hola")
    assert find_invocation(msg("uff !dl", reference=with_link), "!")
    assert find_invocation(msg("uff !dl", reference=plain), "!") is None
    assert find_invocation(msg("uff !gif", reference=plain), "!") is None
    assert find_invocation(
        msg("uff !gif", reference=reply_to(attachments=[SimpleNamespace()])), "!"
    )
    deleted = SimpleNamespace(
        resolved=discord.DeletedReferencedMessage.__new__(
            discord.DeletedReferencedMessage
        ),
        message_id=1,
    )
    assert find_invocation(msg("uff !dl", reference=deleted), "!") is None


# ── Despacho con un Bot real de discord.py ──────────────────────────────────


def _dispatch(content, monkeypatch, *, attachments=(), bot_author=False):
    """Corre process_commands con comandos de la misma firma que los reales y
    devuelve lo que recibieron."""

    async def symbol(_guild):
        return "!"

    monkeypatch.setattr(inline_commands, "guild_symbol", symbol)

    async def run():
        intents = discord.Intents.default()
        intents.message_content = True
        bot = commands.Bot(command_prefix=["!", "purgito "], intents=intents)
        bot._connection.user = SimpleNamespace(id=999)
        calls = []

        @bot.command()
        async def dl(ctx, *, url: str | None = None):
            calls.append(("dl", url))

        @bot.command()
        async def gif(
            ctx, archivo: discord.Attachment | None = None, *, url: str | None = None
        ):
            calls.append(("gif", url, archivo))

        message = msg(content, attachments=attachments, bot=bot_author)
        message._state = bot._connection
        await inline_commands.process_commands(bot, message)
        await asyncio.sleep(0)
        return calls

    return asyncio.run(run())


def test_despacha_el_comando_en_medio_del_texto(monkeypatch):
    assert _dispatch(f"mira\n!dl {LINK}", monkeypatch) == [("dl", LINK)]
    assert _dispatch(f"mira !gif {LINK}", monkeypatch) == [("gif", LINK, None)]


def test_gif_en_medio_del_texto_recibe_el_adjunto(monkeypatch):
    attachment = SimpleNamespace()
    calls = _dispatch("mira !gif", monkeypatch, attachments=[attachment])
    assert calls == [("gif", None, attachment)]


def test_el_comando_al_principio_se_ejecuta_una_sola_vez(monkeypatch):
    assert _dispatch(f"!dl {LINK}", monkeypatch) == [("dl", LINK)]
    assert _dispatch(f"purgito dl {LINK}", monkeypatch) == [("dl", LINK)]


def test_ignora_a_otros_bots(monkeypatch):
    assert _dispatch(f"mira !dl {LINK}", monkeypatch, bot_author=True) == []
