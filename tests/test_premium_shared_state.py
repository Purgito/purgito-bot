"""El webhook (webapi) y el bot tienen que ver el mismo estado Premium aunque
load_extension haya vuelto a ejecutar cogs.premium."""

import asyncio
import sys

import discord
from discord.ext import commands

import cogs
import cogs.premium as imported_before
import db
import premium_state

GUILD = 424242


def test_el_modulo_recargado_comparte_el_estado(monkeypatch, tmp_path):
    # load_extension reemplaza el módulo: se restaura para no afectar otros tests.
    monkeypatch.setitem(sys.modules, "cogs.premium", imported_before)
    monkeypatch.setattr(cogs, "premium", imported_before)
    premium_state.guild_ids.discard(GUILD)

    async def run():
        await db.init_db()
        try:
            await imported_before.set_premium(GUILD, note="guardado antes de arrancar")
            premium_state.guild_ids.clear()  # como un arranque limpio

            bot = commands.Bot(command_prefix="!", intents=discord.Intents.none())
            await bot.load_extension("cogs.premium")
            loaded = sys.modules["cogs.premium"]
            assert loaded is not imported_before
            assert loaded.is_premium_guild(GUILD)
            assert imported_before.is_premium_guild(GUILD)

            # Cancelación por webhook (copia vieja): el bot la ve sin reiniciar.
            await imported_before.unset_premium(GUILD)
            assert not loaded.is_premium_guild(GUILD)
            await imported_before.set_premium(GUILD)
            assert loaded.is_premium_guild(GUILD)
            await imported_before.unset_premium(GUILD)
        finally:
            await db.close_db()

    asyncio.run(run())
