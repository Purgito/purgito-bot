"""Optimizaciones de GIFs (todas OPT-IN): caché por bytes+TTL, vuelo único,
salud 'ok' asíncrona y GIF siguiente precargado. Con los interruptores apagados
el comportamiento es el de siempre (lo cubren test_gif_delivery/dedup)."""

import asyncio

import pytest

import cogs.gifs as gifs_mod
import db
import gif_cache
import pg_support
import perf_probes as pp
import pgdb  # noqa: F401
import r2

GIF = b"GIF89a\x01\x00\x01\x00\x80\x00\x00\xff\xff\xff\x00\x00\x00;"


# --------------------------------------------------------------------------
# ByteTTLCache
# --------------------------------------------------------------------------
def test_cache_acotada_por_bytes_y_lru():
    c = gif_cache.ByteTTLCache(max_bytes=100, ttl=60)
    c.set("a", b"x" * 40)
    c.set("b", b"x" * 40)
    assert c.get("a")  # a pasa a ser la más reciente
    c.set("c", b"x" * 40)  # no cabe: expulsa b (la menos reciente)
    assert c.get("b") is None
    assert c.get("a") and c.get("c")
    assert c.bytes == 80 and c.evictions == 1


def test_cache_rechaza_piezas_grandes():
    c = gif_cache.ByteTTLCache(max_bytes=100, ttl=60, max_item=50)
    c.set("g", b"x" * 51)
    assert len(c) == 0 and c.bytes == 0


def test_cache_caduca_por_ttl():
    now = [0.0]
    c = gif_cache.ByteTTLCache(max_bytes=100, ttl=10, clock=lambda: now[0])
    c.set("a", b"xx")
    now[0] = 9
    assert c.get("a") == b"xx"
    now[0] = 25
    assert c.get("a") is None
    assert c.bytes == 0 and c.expired == 1


def test_cache_reemplazo_no_duplica_bytes():
    c = gif_cache.ByteTTLCache(max_bytes=100, ttl=60)
    c.set("a", b"x" * 30)
    c.set("a", b"y" * 20)
    assert c.bytes == 20 and c.get("a") == b"y" * 20


def test_cache_conmutable_legacy_por_defecto_y_acotada_al_encender(
    monkeypatch, tmp_path
):
    flag = tmp_path / "features.flag"
    monkeypatch.setenv("PERF_FEATURES_FLAG_FILE", str(flag))
    monkeypatch.delenv("PERF_GIF_CACHE", raising=False)
    monkeypatch.setenv("GIF_CACHE_MAX_BYTES", "1000")
    pp.refresh_flags()
    sw = gif_cache.SwitchableCache(gifs_mod._LRUGifCache(4))
    assert sw.active() is sw.legacy  # por defecto: la de siempre
    flag.write_text("gif_cache\n")
    pp.refresh_flags()
    bounded = sw.active()
    assert isinstance(bounded, gif_cache.ByteTTLCache) and bounded.max_bytes == 1000
    sw.set("k", b"abc")
    assert sw.get("k") == b"abc"
    flag.unlink()  # rollback en caliente: sin reiniciar
    pp.refresh_flags()
    assert sw.active() is sw.legacy and sw._bounded is None  # memoria liberada
    assert sw.get("k") is None


def test_cache_por_defecto_sigue_siendo_la_lru_de_128():
    assert isinstance(gifs_mod._GIF_CACHE.legacy, gifs_mod._LRUGifCache)
    assert gifs_mod._GIF_CACHE.legacy._capacity == 128


def test_archivo_de_optimizaciones_ignora_nombres_desconocidos(monkeypatch, tmp_path):
    flag = tmp_path / "f.flag"
    monkeypatch.setenv("PERF_FEATURES_FLAG_FILE", str(flag))
    for env in pp.FEATURES.values():
        monkeypatch.delenv(env, raising=False)
    flag.write_text("# comentario\ngif_cache, trim_outside_lock  # ok\ninventada\n")
    pp.refresh_flags()
    assert pp.feature("gif_cache") and pp.feature("trim_outside_lock")
    assert not pp.feature("gif_prefetch") and not pp.feature("inventada")
    flag.unlink()
    pp.refresh_flags()
    assert not pp.feature("gif_cache")
    monkeypatch.setenv("PERF_GIF_PREFETCH", "1")  # la variable de entorno también vale
    assert pp.feature("gif_prefetch")


# --------------------------------------------------------------------------
# single_flight
# --------------------------------------------------------------------------
def test_vuelo_unico_comparte_una_sola_ejecucion():
    calls = []

    async def factory():
        calls.append(1)
        await asyncio.sleep(0.05)
        return b"ok"

    async def main():
        res = await asyncio.gather(
            *[gif_cache.single_flight("k", factory) for _ in range(5)]
        )
        again = await gif_cache.single_flight("k", factory)
        return res, again

    res, again = asyncio.run(main())
    assert res == [b"ok"] * 5 and again == b"ok"
    assert len(calls) == 2  # una por oleada, no por llamada
    assert gif_cache._inflight == {}


def test_vuelo_unico_propaga_errores_a_todos_y_se_limpia():
    async def factory():
        await asyncio.sleep(0.01)
        raise ValueError("x")

    async def main():
        res = await asyncio.gather(
            *[gif_cache.single_flight("e", factory) for _ in range(3)],
            return_exceptions=True,
        )
        return res

    res = asyncio.run(main())
    assert all(isinstance(r, ValueError) for r in res)
    assert gif_cache._inflight == {}


def test_vuelo_unico_cancelar_al_primero_no_mata_a_los_demas():
    async def factory():
        await asyncio.sleep(0.05)
        return b"ok"

    async def main():
        first = asyncio.create_task(gif_cache.single_flight("c", factory))
        await asyncio.sleep(0.01)
        second = asyncio.create_task(gif_cache.single_flight("c", factory))
        await asyncio.sleep(0.01)
        first.cancel()
        return await second

    assert asyncio.run(main()) == b"ok"


# --------------------------------------------------------------------------
# get_live_gif con interruptores
# --------------------------------------------------------------------------
@pytest.fixture
def gif_env(monkeypatch, tmp_path):
    monkeypatch.setenv("PERF_PROBES_FLAG_FILE", str(tmp_path / "x"))
    monkeypatch.setenv("PERF_PROBES", "gif")
    pp.reset()
    pp.refresh_flags()
    for env in pp.FEATURES.values():  # parten apagadas aunque el entorno las encienda
        monkeypatch.delenv(env, raising=False)
    gifs_mod._PREFETCHED.clear()
    gifs_mod._prefetching.clear()
    monkeypatch.setattr(gifs_mod, "MIN_GIFS_PER_GUILD", 1)
    monkeypatch.setattr(r2, "gifs_available", lambda: False)
    yield
    gifs_mod._PREFETCHED.clear()
    pp.reset()
    monkeypatch.delenv("PERF_PROBES", raising=False)
    pp.refresh_flags()


def _install(monkeypatch, cands, health_log, fetch_log):
    async def count(_g):
        return 99

    async def rand(_g, limit=3):
        return list(cands)[:limit]

    async def health(gif_id, status):
        await asyncio.sleep(0.05)  # una escritura "lenta" bajo el lock
        health_log.append((gif_id, status))
        return False

    async def fetch(url, timeout=8.0):
        fetch_log.append(url)
        return GIF

    monkeypatch.setattr(gifs_mod, "count_gif_urls", count)
    monkeypatch.setattr(gifs_mod, "get_random_gif_candidates", rand)
    monkeypatch.setattr(gifs_mod, "record_gif_health_check", health)
    monkeypatch.setattr(gifs_mod, "fetch_gif_bytes", fetch)


def test_salud_inline_por_defecto_espera_la_escritura(gif_env, monkeypatch):
    health, fetch = [], []
    _install(
        monkeypatch,
        [
            {
                "id": 1,
                "url": "https://tenor.com/x.gif",
                "media_url": None,
                "content_hash": None,
            }
        ],
        health,
        fetch,
    )
    monkeypatch.delenv("PERF_GIF_ASYNC_HEALTH", raising=False)

    async def main():
        f = await gifs_mod.get_live_gif(1)
        return f, list(health)

    f, seen = asyncio.run(main())
    assert f is not None and seen == [(1, "ok")]  # ya escrita al volver


def test_salud_asincrona_no_retrasa_la_respuesta_y_termina(gif_env, monkeypatch):
    health, fetch = [], []
    _install(
        monkeypatch,
        [
            {
                "id": 7,
                "url": "https://tenor.com/x.gif",
                "media_url": None,
                "content_hash": None,
            }
        ],
        health,
        fetch,
    )
    monkeypatch.setenv("PERF_GIF_ASYNC_HEALTH", "1")

    async def main():
        f = await gifs_mod.get_live_gif(1)
        antes = list(health)
        await asyncio.gather(*list(gifs_mod._bg_tasks))
        return f, antes, list(health)

    f, antes, despues = asyncio.run(main())
    assert f is not None and antes == [] and despues == [(7, "ok")]


def test_salud_asincrona_un_fallo_no_rompe_la_respuesta(gif_env, monkeypatch):
    health, fetch = [], []
    _install(
        monkeypatch,
        [
            {
                "id": 7,
                "url": "https://tenor.com/x.gif",
                "media_url": None,
                "content_hash": None,
            }
        ],
        health,
        fetch,
    )

    async def boom(gif_id, status):
        raise RuntimeError("db caída")

    monkeypatch.setattr(gifs_mod, "record_gif_health_check", boom)
    monkeypatch.setenv("PERF_GIF_ASYNC_HEALTH", "1")

    async def main():
        f = await gifs_mod.get_live_gif(1)
        await asyncio.gather(*list(gifs_mod._bg_tasks))
        return f

    assert asyncio.run(main()) is not None
    assert any(r["name"] == "gif.health_write" for r in pp.summary())


def test_precarga_usa_el_gif_ya_descargado_y_lo_consume(gif_env, monkeypatch):
    health, fetch = [], []
    c1 = {
        "id": 1,
        "url": "https://tenor.com/a.gif",
        "media_url": None,
        "content_hash": None,
    }
    c2 = {
        "id": 2,
        "url": "https://tenor.com/b.gif",
        "media_url": None,
        "content_hash": None,
    }
    _install(monkeypatch, [c1], health, fetch)
    monkeypatch.setenv("PERF_GIF_CACHE", "1")
    monkeypatch.setenv("PERF_GIF_PREFETCH", "1")
    monkeypatch.setattr(gifs_mod, "_GIF_CACHE", gif_cache.ByteTTLCache(10_000, 60))
    gifs_mod._PREFETCHED.clear()

    served_next = {"n": 0}

    async def rand(_g, limit=3):
        # 1.ª llamada (servir) -> c1; 2.ª (precarga) -> c2
        served_next["n"] += 1
        return [c1] if served_next["n"] == 1 else [c2]

    async def exists(guild_id, gif_id):
        return c2 if gif_id == 2 else None

    monkeypatch.setattr(gifs_mod, "get_random_gif_candidates", rand)
    monkeypatch.setattr("db.get_gif_candidate", exists)

    async def main():
        await gifs_mod.get_live_gif(1)  # sirve c1 y dispara la precarga de c2
        await asyncio.gather(*list(gifs_mod._bg_tasks))
        assert 1 in gifs_mod._PREFETCHED
        fetch.clear()
        await gifs_mod.get_live_gif(1)  # debe usar c2 SIN llamar a rand
        return list(fetch)

    asyncio.run(main())
    rows = {(r["name"], r["label"]): r for r in pp.summary()}
    assert ("gif.prefetch", "used") in rows and ("gif.prefetch", "ready") in rows


def test_precarga_descarta_gif_borrado(gif_env, monkeypatch):
    c = {
        "id": 5,
        "url": "https://tenor.com/a.gif",
        "media_url": None,
        "content_hash": None,
    }

    async def gone(guild_id, gif_id):
        return None

    monkeypatch.setattr("db.get_gif_candidate", gone)
    gifs_mod._PREFETCHED[1] = (c, __import__("time").monotonic())
    assert asyncio.run(gifs_mod._take_prefetched(1)) is None
    assert 1 not in gifs_mod._PREFETCHED
    assert ("gif.prefetch", "gone") in {(r["name"], r["label"]) for r in pp.summary()}


def test_precarga_caducada_no_se_usa(gif_env, monkeypatch):
    c = {"id": 5, "url": "u", "media_url": None, "content_hash": None}
    gifs_mod._PREFETCHED[1] = (c, __import__("time").monotonic() - 10_000)
    assert asyncio.run(gifs_mod._take_prefetched(1)) is None


def test_get_gif_candidate_filtra_por_guild(monkeypatch):
    monkeypatch.setattr(db, "_db", db._db, raising=False)

    async def main():
        conn = await pg_support.connect()
        await conn.executescript(db.SCHEMA)
        await conn.commit()
        db._db = conn
        try:
            await conn.execute(
                "INSERT INTO corpus_gifs (guild_id, url) VALUES (?, ?)",
                (111, "https://tenor.com/z.gif"),
            )
            await conn.commit()
            row = await db.get_random_gif_candidates(111, limit=1)
            gid = row[0]["id"]
            assert (await db.get_gif_candidate(111, gid))[
                "url"
            ] == "https://tenor.com/z.gif"
            assert await db.get_gif_candidate(222, gid) is None
            assert await db.get_gif_candidate(111, gid + 999) is None
        finally:
            db._db = None
            await conn.close()

    asyncio.run(main())
