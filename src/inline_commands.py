"""`dl` y `gif` escritos en medio de un mensaje ("mira esto !dl <link>").

discord.py solo reconoce un comando de texto al principio del mensaje. Acá se
cubre el resto: texto antes, en la misma línea o en líneas anteriores. Para no
activarse por accidente:

- hace falta el prefijo (símbolo del servidor o "purgito ") como palabra
  suelta, seguido de `dl` o `gif`;
- lo escrito en bloques de código, código en línea o citas no cuenta;
- solo se ejecuta si hay algo que procesar (link, adjunto o respuesta). Si no,
  el bot no dice nada.

Al principio del mensaje no cambia nada: eso lo sigue resolviendo discord.py.
"""

import re
from typing import NamedTuple

import discord
from discord.ext import commands
from discord.ext.commands.view import StringView

import config
from cogs.download import _is_supported_url
from db import DEFAULT_COMMAND_PREFIX, get_guild_prefix

INLINE_COMMANDS = ("dl", "gif")

_URL_RE = re.compile(r"https?://[^\s<>\"'`|]+", re.IGNORECASE)
# Bloque ``` (aunque quede sin cerrar), código en línea, cita de todo lo que
# sigue (">>> ") y cita de una línea ("> ").
_IGNORED_RES = (
    re.compile(r"```.*?(?:```|\Z)", re.DOTALL),
    re.compile(r"(`+)[^\n]*?\1"),
    re.compile(r"^[ \t]*>>> .*", re.MULTILINE | re.DOTALL),
    re.compile(r"^[ \t]*> .*", re.MULTILINE),
)


class Invocation(NamedTuple):
    command: str
    prefix: str
    url: str | None


def might_invoke(content: str) -> bool:
    """Filtro barato antes de consultar el prefijo del servidor en la base."""
    lowered = content.lower()
    return "dl" in lowered or "gif" in lowered


def _mask(content: str) -> str:
    """Reemplaza código y citas por espacios, sin cambiar las posiciones."""
    for pattern in _IGNORED_RES:
        content = pattern.sub(lambda m: re.sub(r"[^\n]", " ", m.group(0)), content)
    return content


def _urls(text: str) -> list[str]:
    return [u.rstrip(".,;:!?)]}") for u in _URL_RE.findall(text)]


def _reply_has_input(message: discord.Message, command: str) -> bool:
    reference = message.reference
    if reference is None:
        return False
    resolved = reference.resolved
    if resolved is None:
        # Fuera de caché: lo busca el propio comando.
        return reference.message_id is not None
    if isinstance(resolved, discord.DeletedReferencedMessage):
        return False
    embeds = getattr(resolved, "embeds", None) or []
    content = getattr(resolved, "content", "") or ""
    if command == "dl":
        candidates = _urls(content) + [e.url for e in embeds if e.url]
        return any(_is_supported_url(u) for u in candidates)
    return bool(
        embeds
        or getattr(resolved, "attachments", None)
        or getattr(resolved, "components", None)
        or getattr(resolved, "message_snapshots", None)
        or _urls(content)
    )


def find_invocation(message: discord.Message, symbol: str) -> Invocation | None:
    """La primera invocación de `dl`/`gif` del mensaje que tenga qué procesar."""
    content = message.content or ""
    if not might_invoke(content):
        return None
    word = f"{config.BOT_TRIGGER_NAME} "
    pattern = re.compile(
        rf"(?<!\S)({re.escape(symbol)}|(?i:{re.escape(word)}))"
        rf"({'|'.join(INLINE_COMMANDS)})(?!\S)"
    )
    masked = _mask(content)
    for match in pattern.finditer(masked):
        prefix, command = match.group(1), match.group(2)
        # El link que sigue al comando manda; si no hay, vale uno anterior.
        links = _urls(masked[match.end() :]) + _urls(masked[: match.start()])
        if command == "dl":
            links = [u for u in links if _is_supported_url(u)]
            has_input = bool(links) or _reply_has_input(message, command)
        else:
            has_input = bool(
                links
                or message.attachments
                or getattr(message, "message_snapshots", None)
                or _reply_has_input(message, command)
            )
        if has_input:
            return Invocation(command, prefix, links[0] if links else None)
    return None


async def guild_symbol(guild: discord.Guild | None) -> str:
    if guild is None:
        return DEFAULT_COMMAND_PREFIX
    return await get_guild_prefix(guild.id) or DEFAULT_COMMAND_PREFIX


async def is_inline_command(message: discord.Message) -> bool:
    """Para los listeners que no deben tratar un comando como charla."""
    if not might_invoke(message.content or ""):
        return False
    return find_invocation(message, await guild_symbol(message.guild)) is not None


async def process_commands(bot: commands.Bot, message: discord.Message) -> None:
    """Reemplazo de Bot.process_commands: primero el comando normal y, si el
    mensaje no empieza con uno, `dl`/`gif` en medio del texto."""
    if message.author.bot:
        return
    ctx = await bot.get_context(message)
    if ctx.command is None and might_invoke(message.content or ""):
        found = find_invocation(message, await guild_symbol(message.guild))
        command = bot.get_command(found.command) if found else None
        if command is not None:
            ctx = commands.Context(
                message=message,
                bot=bot,
                view=StringView(found.url or ""),
                prefix=found.prefix,
                command=command,
                invoked_with=found.command,
            )
    await bot.invoke(ctx)
