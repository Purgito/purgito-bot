"""Recortes del corpus fuera de `_db_lock` (PERF_TRIM_OUTSIDE_LOCK=1, opt-in).

Lo que hay que demostrar: (1) mismo resultado que el recorte de siempre, (2) no toma
el lock global, (3) por lotes, (4) NUNCA espera filas tomadas por otra transacción
(sin interbloqueo con borrados de privacidad) y (5) con el interruptor apagado
sigue el camino de siempre."""

import asyncio
import time

import pytest

import db
import pg_support
import pgdb  # noqa: F401

_G, _C = 1, 10


@pytest.fixture
def lab(monkeypatch):
    monkeypatch.setenv("MAX_CORPUS_MESSAGES_PER_GUILD_FREE", "5")
    monkeypatch.setenv("MAX_USER_CORPUS_MESSAGES_PER_GUILD_FREE", "5")
    monkeypatch.setenv("MAX_CORPUS_MESSAGES_PER_GUILD_TOTAL_FREE", "8")
    monkeypatch.setenv("PERF_TRIM_OUTSIDE_LOCK", "1")
    monkeypatch.setattr(db, "_TRIM_BATCH_ROWS", 3)
    conn = asyncio.run(pg_support.connect(max_size=6))
    monkeypatch.setattr(db, "_db", conn)
    monkeypatch.setattr(db, "_trim_unlocked_sem", None)
    yield conn
    asyncio.run(conn.close())


async def _fill(conn, n, channel=_C, guild=_G):
    for i in range(n):
        await conn.execute(
            "INSERT INTO corpus_messages (guild_id, channel_id, message_id, content, author_id) "
            "VALUES (?,?,?,?,?)",
            (guild, channel, guild * 10_000 + channel * 100 + i, f"m{i}", 7),
        )
    await conn.commit()


async def _ids(conn, channel=_C, guild=_G):
    cur = await conn.execute(
        "SELECT id FROM corpus_messages WHERE guild_id=? AND channel_id=? ORDER BY id",
        (guild, channel),
    )
    return [r[0] for r in await cur.fetchall()]


def test_mismo_resultado_que_el_recorte_clasico_y_por_lotes(lab, monkeypatch):
    async def run(flag):
        monkeypatch.setenv("PERF_TRIM_OUTSIDE_LOCK", flag)
        await lab.execute("DELETE FROM corpus_messages")
        await lab.commit()
        await _fill(lab, 17)
        before = await _ids(lab)
        await db.trim_corpus_if_needed(_G, _C)
        return before, await _ids(lab)

    b1, a1 = asyncio.run(run("0"))
    b2, a2 = asyncio.run(run("1"))
    assert len(a1) == len(a2) == 5
    # se conservan SIEMPRE los 5 más nuevos (por posición relativa)
    assert a1 == b1[-5:] and a2 == b2[-5:]


def test_no_toma_el_lock_global(lab):
    async def main():
        await _fill(lab, 12)
        async with db._db_lock:  # lock global ocupado por otra escritura lenta
            await asyncio.wait_for(db.trim_corpus_if_needed(_G, _C), timeout=3)
        return await _ids(lab)

    assert len(asyncio.run(main())) == 5


def test_con_flag_apagado_si_espera_el_lock(lab, monkeypatch):
    monkeypatch.setenv("PERF_TRIM_OUTSIDE_LOCK", "0")

    async def main():
        await _fill(lab, 12)
        async with db._db_lock:
            with pytest.raises(asyncio.TimeoutError):
                await asyncio.wait_for(db.trim_corpus_if_needed(_G, _C), timeout=0.3)

    asyncio.run(main())


def test_skip_locked_no_espera_ni_interbloquea_con_otra_transaccion(lab):
    async def main():
        await _fill(lab, 12)
        ids = await _ids(lab)
        # Otra transacción (p. ej. un borrado por privacidad) tiene tomadas las 3 más viejas
        async with lab.pool.acquire() as other:
            tx = other.transaction()
            await tx.start()
            await other.fetch(
                "SELECT id FROM corpus_messages WHERE id = ANY($1) FOR UPDATE", ids[:3]
            )
            t0 = time.perf_counter()
            await asyncio.wait_for(db.trim_corpus_if_needed(_G, _C), timeout=3)
            took = time.perf_counter() - t0
            mid = await _ids(lab)
            await tx.commit()
        # no esperó; de las 7 sobrantes borró las 4 libres; las 3 tomadas se saltaron
        # y NO se borró ninguna más nueva en su lugar
        assert took < 1.0
        assert mid == ids[:3] + ids[7:]
        # el siguiente recorte (ya sin filas tomadas) termina el trabajo
        await db.trim_corpus_if_needed(_G, _C)
        return await _ids(lab), ids

    final, ids = asyncio.run(main())
    assert final == ids[-5:]  # y el siguiente recorte termina el trabajo


def test_la_otra_transaccion_puede_borrar_mientras_se_recorta(lab):
    async def main():
        await _fill(lab, 20)

        async def privacidad():
            async with db._db_lock:
                await lab.execute("DELETE FROM corpus_messages WHERE author_id=7")
                await lab.commit()

        await asyncio.wait_for(
            asyncio.gather(db.trim_corpus_if_needed(_G, _C), privacidad()), timeout=5
        )
        return await _ids(lab)

    assert asyncio.run(main()) == []  # sin interbloqueo y sin dejar basura


def test_user_corpus_y_total_por_guild(lab):
    async def main():
        for i in range(12):
            await lab.execute(
                "INSERT INTO user_corpus (guild_id, author_id, author_name, channel_id, message_id, content) "
                "VALUES (?,?,?,?,?,?)",
                (_G, 7, "a", _C, 900 + i, f"u{i}"),
            )
        await lab.commit()
        await db.trim_user_corpus_if_needed(_G, 7)
        cur = await lab.execute(
            "SELECT COUNT(*) FROM user_corpus WHERE guild_id=?", (_G,)
        )
        users = (await cur.fetchone())[0]
        await _fill(lab, 10, channel=10)
        await _fill(lab, 10, channel=20)
        await db.trim_guild_total_if_needed(_G)
        cur = await lab.execute(
            "SELECT COUNT(*) FROM corpus_messages WHERE guild_id=?", (_G,)
        )
        return users, (await cur.fetchone())[0]

    users, total = asyncio.run(main())
    assert users == 5
    assert total <= 8


def test_sonda_registra_la_etapa(lab, monkeypatch, tmp_path):
    import perf_probes as pp

    monkeypatch.setenv("PERF_PROBES_FLAG_FILE", str(tmp_path / "x"))
    monkeypatch.setenv("PERF_PROBES", "lock")
    pp.reset()
    pp.refresh_flags()

    async def main():
        await _fill(lab, 9)
        await db.trim_corpus_if_needed(_G, _C)

    asyncio.run(main())
    names = {(r["name"], r["label"]) for r in pp.summary()}
    assert ("lock.trim", "corpus_unlocked") in names
    monkeypatch.delenv("PERF_PROBES")
    pp.refresh_flags()
    pp.reset()
