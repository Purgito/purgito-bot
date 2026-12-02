"""Ciclo de vida de los datos con mensajes sintéticos (auditoría 2026-12-01).

Los dobles de mensaje llevan `created_at` con zona UTC, como discord.Message real.
Cubre: aprendizaje → exportación → eliminación; retención de 30 días; edición y borrado
en Discord; exclusión global; y que el borrado invalida el modelo Markov cacheado.
"""

import asyncio
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

import db
import generation
import privacy_requests as pr
from cogs.chat import Chat


@pytest.fixture
def clean():
    asyncio.run(db.init_db())

    async def _c():
        conn = await db.get_db()
        async with db._db_lock:
            for t in (
                "privacy_requests",
                "privacy_request_log",
                "user_corpus",
                "corpus_messages",
                "gif_senders",
                "excluded_users",
                "deleted_user_tombstones",
                "audit_log",
            ):
                await conn.execute(f"DELETE FROM {t}")
            await conn.commit()

    asyncio.run(_c())
    generation._markov_cache.clear()
    yield


def msg(mid, uid, text, created=None, ch=5):
    return SimpleNamespace(
        id=mid,
        channel=SimpleNamespace(id=ch),
        author=SimpleNamespace(id=uid, display_name=f"u{uid}", bot=False),
        content=text,
        created_at=created or datetime.now(timezone.utc),
    )


async def counts(uid=None):
    conn = await db.get_db()
    out = {}
    for t in ("corpus_messages", "user_corpus"):
        q = f"SELECT count(*) FROM {t}" + (" WHERE author_id=?" if uid else "")
        async with conn.execute(q, (uid,) if uid else ()) as c:
            out[t] = (await c.fetchone())[0]
    return out


def test_ciclo_aprender_exportar_eliminar(clean):
    async def go():
        cog = Chat(MagicMock())
        for g in (900, 901):
            for i in range(3):
                assert (
                    await cog._save_message_to_corpus(
                        g,
                        msg(
                            g * 100 + i,
                            31,
                            f"mensaje sintetico numero {i} del usuario A",
                        ),
                    )
                    == "saved"
                )
            await cog._save_message_to_corpus(
                g, msg(g * 100 + 50, 32, "mensaje del usuario B que debe sobrevivir")
            )
        export = await db.build_user_export(31)
        assert sum(len(v) for v in export["messages_by_guild"].values()) == 6
        _, created = await pr.create_request(31, source="api")
        assert created
        res = await pr.process_due(generation.forget_user, limit=5)
        assert res == {"completed": 1, "failed": 0}
        assert await counts(31) == {"corpus_messages": 0, "user_corpus": 0}
        assert (await counts(32))["corpus_messages"] == 2
        conn = await db.get_db()
        async with conn.execute(
            "SELECT count(*) FROM deleted_user_tombstones WHERE user_id=31"
        ) as c:
            assert (await c.fetchone())[0] == 1

    asyncio.run(go())


def test_retencion_30_dias(clean):
    async def go():
        cog = Chat(MagicMock())
        old = datetime.now(timezone.utc) - timedelta(days=31)
        assert (
            await cog._save_message_to_corpus(
                900, msg(1, 31, "mensaje viejo sintetico de prueba", old)
            )
            == "discarded"
        )
        assert (
            await cog._save_message_to_corpus(
                900, msg(2, 31, "mensaje reciente sintetico de prueba")
            )
            == "saved"
        )
        vencido = (datetime.now(timezone.utc) - timedelta(days=31)).strftime(
            "%Y-%m-%d %H:%M:%S"
        )
        conn = await db.get_db()
        async with db._db_lock:
            await conn.execute("UPDATE corpus_messages SET created_at=?", (vencido,))
            await conn.execute("UPDATE user_corpus SET created_at=?", (vencido,))
            await conn.commit()
        r = await db.purge_expired_corpus(30)
        assert r["corpus_messages"] == 1 and r["user_corpus"] == 1
        assert await counts() == {"corpus_messages": 0, "user_corpus": 0}

    asyncio.run(go())


def test_editar_o_borrar_en_discord_lo_retira(clean):
    async def go():
        cog = Chat(MagicMock())
        await cog._save_message_to_corpus(
            900, msg(11, 31, "mensaje sintetico que se editara")
        )
        await cog._save_message_to_corpus(
            900, msg(12, 31, "mensaje sintetico que se borrara")
        )
        await cog.on_raw_message_edit(
            SimpleNamespace(guild_id=900, message_id=11, data={"content": "x"})
        )
        await cog.on_raw_message_delete(SimpleNamespace(guild_id=900, message_id=12))
        assert await counts() == {"corpus_messages": 0, "user_corpus": 0}

    asyncio.run(go())


@pytest.mark.parametrize("guild", [db.GLOBAL_EXCLUSION_GUILD_ID, 900])
def test_exclusion_global_y_por_servidor_bloquean_el_aprendizaje(clean, guild):
    async def go():
        cog = Chat(MagicMock())
        # set_user_exclusion(guild, user, exclude_interaction, exclude_learning)
        await db.set_user_exclusion(guild, 31, False, True)
        assert (
            await cog._save_message_to_corpus(
                900, msg(21, 31, "mensaje sintetico de persona excluida")
            )
            == "discarded"
        )
        assert await counts() == {"corpus_messages": 0, "user_corpus": 0}

    asyncio.run(go())


def test_eliminar_invalida_el_modelo_markov_cacheado(clean):
    """Camino natural: tras el recorte por autor siguen existiendo sus filas más recientes
    en user_corpus, así que forget_user reconoce el servidor y tira la caché del modelo."""

    async def go():
        cog = Chat(MagicMock())
        for i in range(60):
            await cog._save_message_to_corpus(
                900,
                msg(
                    1000 + i, 40 + (i % 3), f"palabra{i % 7} comun frase sintetica {i}"
                ),
            )
        secreto = "zzunicosecreto"
        for i in range(8):
            await cog._save_message_to_corpus(
                900, msg(2000 + i, 31, f"{secreto} {secreto} frase unica numero {i}")
            )
        # recorte por autor al límite (el que aplica note_user_corpus_insert cada 50 altas)
        import os

        os.environ["MAX_USER_CORPUS_MESSAGES_PER_GUILD_FREE"] = "3"
        try:
            await db.trim_user_corpus_if_needed(900, 31)
        finally:
            del os.environ["MAX_USER_CORPUS_MESSAGES_PER_GUILD_FREE"]
        conn = await db.get_db()
        async with conn.execute(
            "SELECT count(*) FROM user_corpus WHERE author_id=31"
        ) as c:
            restantes = (await c.fetchone())[0]
        model = await generation.build_markov_model(900)
        assert model is not None and 900 in generation._markov_cache
        rep = await generation.forget_user(31)
        return restantes, rep["guild_ids"], 900 in generation._markov_cache

    restantes, guilds, sigue_en_cache = asyncio.run(go())
    assert restantes == 3, (
        "el recorte aplicó el límite y conserva las filas más recientes"
    )
    assert guilds == [900]
    assert sigue_en_cache is False
