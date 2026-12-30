"""Base de internacionalización de Purgito.

Los strings viven en src/locales/<locale>.json (claves planas con puntos).
Resolución de idioma: configuración del servidor (tabla settings.locale),
con español latino neutro como default. Fallback de claves: locale → es → clave.

Uso:
    from i18n import t, guild_locale
    locale = await guild_locale(guild_id)
    texto = t("settings.title", locale, guild=guild.name)
"""

import json
import logging
import os

from discord import Locale, app_commands

from db import get_guild_locale, set_guild_locale
from utils import LRUDict

log = logging.getLogger(__name__)

DEFAULT_LOCALE = "es"
# (código, nombre nativo) — agregar aquí al sumar un idioma nuevo.
SUPPORTED_LOCALES = [
    ("es", "Español"),
    ("en", "English"),
]

_LOCALES_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "locales")

_strings: dict[str, dict[str, str]] = {}
_guild_locales: LRUDict = LRUDict(1024)


def _load_locales() -> None:
    for code, _name in SUPPORTED_LOCALES:
        path = os.path.join(_LOCALES_DIR, f"{code}.json")
        try:
            with open(path, encoding="utf-8") as f:
                _strings[code] = json.load(f)
        except Exception:
            log.exception("No se pudo cargar el locale %s (%s)", code, path)
            _strings.setdefault(code, {})


_load_locales()


def t(key: str, locale: str = DEFAULT_LOCALE, **kwargs) -> str:
    """Resuelve un string por clave. Fallback: locale pedido → es → la clave misma."""
    value = _strings.get(locale, {}).get(key)
    if value is None:
        value = _strings.get(DEFAULT_LOCALE, {}).get(key)
    if value is None:
        log.warning("i18n: clave faltante %r (locale=%s)", key, locale)
        return key
    if kwargs:
        try:
            return value.format(**kwargs)
        except Exception:
            log.exception("i18n: error formateando %r", key)
            return value
    return value


def is_supported(locale: str) -> bool:
    return any(code == locale for code, _ in SUPPORTED_LOCALES)


async def guild_locale(guild_id: int | None) -> str:
    """Idioma efectivo de un guild (cacheado). Default: español latino neutro."""
    if guild_id is None:
        return DEFAULT_LOCALE
    cached = _guild_locales.get(guild_id)
    if cached is not None:
        return cached
    locale = await get_guild_locale(guild_id) or DEFAULT_LOCALE
    if not is_supported(locale):
        locale = DEFAULT_LOCALE
    _guild_locales[guild_id] = locale
    return locale


def client_locale(discord_locale: Locale | str | None) -> str:
    """Idioma del cliente de Discord ("es-ES", "es-419", "en-GB"...) llevado a
    uno soportado; inglés para todo lo que no tenemos."""
    language = str(discord_locale or "").split("-")[0]
    return language if is_supported(language) else "en"


async def context_locale(ctx) -> str:
    """Idioma de la respuesta a un comando.

    Con un slash en un MD o grupo privado, o por instalación personal en un
    servidor donde Purgito no está, no hay configuración de servidor que
    respetar: manda el idioma del cliente de quien lo usa. El resto (comandos de
    texto y servidores con Purgito) sigue como siempre.
    """
    interaction = ctx.interaction
    if interaction is not None and (
        ctx.guild is None or not interaction.is_guild_integration()
    ):
        return client_locale(interaction.locale)
    return await guild_locale(ctx.guild.id if ctx.guild else None)


async def set_locale(guild_id: int, locale: str) -> None:
    if not is_supported(locale):
        raise ValueError(f"Locale no soportado: {locale}")
    await set_guild_locale(guild_id, locale)
    _guild_locales[guild_id] = locale


# Idioma del cliente de Discord (no el locale del guild) -> nuestro código de
# locale. Solo inglés por ahora -- ver auditoría de i18n del 2026-08-09.
_DISCORD_LOCALE_MAP = {
    Locale.american_english: "en",
    Locale.british_english: "en",
}


class CommandTranslator(app_commands.Translator):
    """Traduce la descripción de los slash commands según el idioma del
    cliente de Discord de quien los ve (independiente del locale del guild).
    Los nombres de los comandos NO se traducen a propósito: /help y otros
    textos hardcodeados en español (ver H3 de la auditoría) siguen
    refiriéndose a los comandos por su nombre base."""

    async def translate(
        self,
        string: app_commands.locale_str,
        locale: Locale,
        context: app_commands.TranslationContext,
    ) -> str | None:
        location = context.location
        if location == app_commands.TranslationContextLocation.command_description:
            command, suffix = context.data, "description"
        elif location == app_commands.TranslationContextLocation.parameter_description:
            command, suffix = context.data.command, f"param.{context.data.name}"
        else:
            return None
        target = _DISCORD_LOCALE_MAP.get(locale)
        # Un comando de instalación personal se ve fuera de cualquier servidor:
        # ahí todo idioma que no es español cae en inglés.
        installs = getattr(command, "allowed_installs", None)
        if (
            target is None
            and getattr(installs, "user", False)
            and client_locale(locale) == "en"
        ):
            target = "en"
        if target is None:
            return None
        return _strings.get(target, {}).get(f"commands.{command.name}.{suffix}")
