"""Sondas de db_lock: espera, retención, commit y sitio (nombre de función)."""

import asyncio

import pytest

import pg_support

import db
import perf_probes as pp


@pytest.fixture(autouse=True)
def _limpio(monkeypatch, tmp_path):
    # restaura db._db / db._db_loop al terminar (no contaminar a otros tests)
    monkeypatch.setattr(db, "_db", db._db, raising=False)
    monkeypatch.setattr(db, "_db_loop", getattr(db, "_db_loop", None), raising=False)
    monkeypatch.delenv("PERF_PROBES", raising=False)
    monkeypatch.setenv("PERF_PROBES_FLAG_FILE", str(tmp_path / "x.flag"))
    pp.reset()
    pp.refresh_flags()
    yield
    pp.reset()
    pp.refresh_flags()


async def _escritor_lento():
    async with db._db_lock:
        await asyncio.sleep(0.12)


async def _escritor_rapido():
    async with db._db_lock:
        pass


def _run(coro_factory):
    async def main():
        conn = await pg_support.connect()
        db._db = conn
        db._db_loop = asyncio.get_running_loop()
        try:
            return await coro_factory()
        finally:
            await conn.close()

    return asyncio.run(main())


def test_lock_mide_espera_y_retencion_por_sitio(monkeypatch):
    monkeypatch.setenv("PERF_PROBES", "lock")
    pp.refresh_flags()

    async def escenario():
        a = asyncio.create_task(_escritor_lento())
        await asyncio.sleep(0.02)
        await _escritor_rapido()  # espera a que el lento suelte el lock
        await a

    _run(escenario)
    rows = {(r["name"], r["label"]): r for r in pp.summary()}
    assert rows[("lock.hold", "_escritor_lento")]["max"] >= 100
    assert rows[("lock.wait", "_escritor_rapido")]["max"] >= 80
    assert ("lock.commit", "_escritor_lento") in rows
    assert ("lock.pool_wait", "_escritor_rapido") in rows


def test_lock_sin_sondas_no_registra_y_sigue_funcionando():
    async def escenario():
        await _escritor_rapido()
        await _escritor_lento()

    _run(escenario)
    assert pp.summary() == []


def test_lock_con_excepcion_libera_y_mide(monkeypatch):
    monkeypatch.setenv("PERF_PROBES", "lock")
    pp.refresh_flags()

    async def falla():
        async with db._db_lock:
            raise ValueError("x")

    async def escenario():
        with pytest.raises(ValueError):
            await falla()
        await _escritor_rapido()  # el lock quedó libre

    _run(escenario)
    names = {(r["name"], r["label"]) for r in pp.summary()}
    assert ("lock.hold", "falla") in names
