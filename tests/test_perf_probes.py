"""Sondas PERF_PROBES y executors: apagadas por defecto, agregadas, sin contenido."""

import asyncio
import json
import logging
import threading
import time

import pytest

import executors
import perf_probes as pp


@pytest.fixture(autouse=True)
def _limpio(monkeypatch, tmp_path):
    monkeypatch.delenv("PERF_PROBES", raising=False)
    monkeypatch.delenv("PERF_EXECUTORS", raising=False)
    monkeypatch.setenv("PERF_PROBES_FLAG_FILE", str(tmp_path / "no-existe.flag"))
    pp.reset()
    pp.refresh_flags()
    yield
    pp.uninstall_http_probe()
    pp.reset()
    pp.refresh_flags()
    executors.shutdown()


def _on(monkeypatch, value="1"):
    monkeypatch.setenv("PERF_PROBES", value)
    pp.refresh_flags()


def test_apagado_por_defecto_no_registra_nada():
    assert not pp.any_enabled()
    pp.observe("markov.build", 5)
    pp.count("gif.cache", "hit")
    with pp.stage("gif.fetch", "r2"):
        pass
    assert pp.summary() == []


def test_stage_apagado_es_singleton_sin_estado():
    assert pp.stage("gif.fetch") is pp.stage("lock.wait", "x")


def test_parse_groups():
    assert pp.parse_groups("") == pp.ALL_GROUPS
    assert pp.parse_groups("1") == pp.ALL_GROUPS
    assert pp.parse_groups("off") == frozenset()
    assert pp.parse_groups("loop, lock ,inventado") == {"loop", "lock"}
    assert pp.parse_groups(None) == frozenset()


def test_grupos_selectivos(monkeypatch):
    _on(monkeypatch, "gif")
    pp.observe("gif.fetch", 10, "r2")
    pp.observe("markov.build", 10)
    names = {r["name"] for r in pp.summary()}
    assert names == {"gif.fetch"}


def test_archivo_interruptor_enciende_y_apaga(monkeypatch, tmp_path):
    flag = tmp_path / "f.flag"
    monkeypatch.setenv("PERF_PROBES_FLAG_FILE", str(flag))
    pp.refresh_flags()
    assert not pp.any_enabled()
    flag.write_text("")
    pp.refresh_flags()
    assert pp.enabled("lock") and pp.enabled("http")
    flag.write_text("loop")
    pp.refresh_flags()
    assert pp.enabled("loop") and not pp.enabled("lock")
    flag.unlink()
    pp.refresh_flags()
    assert not pp.any_enabled()


def test_cuantiles_y_ventana(monkeypatch):
    _on(monkeypatch)
    for v in [1] * 90 + [400] * 9 + [9000]:
        pp.observe("markov.generate", v)
    row = pp.summary()[0]
    assert row["n"] == 100
    assert row["p50"] <= 2
    assert 200 <= row["p95"] <= 500
    assert row["p99"] >= 300 and row["max"] == 9000
    # la ventana siguiente empieza vacía
    assert pp.summary() == []
    pp.observe("markov.generate", 7)
    assert pp.summary()[0]["n"] == 1


def test_etiquetas_enmascaran_ids_y_acotan_cardinalidad(monkeypatch):
    _on(monkeypatch)
    pp.observe("gif.fetch", 1, "guild 123456789012345678")
    labels = {r["label"] for r in pp.summary()}
    assert labels == {"guild #"}
    for i in range(pp._MAX_SERIES + 50):
        pp.observe("gif.fetch", 1, f"etiqueta{i}")
    assert len(pp._series) <= pp._MAX_SERIES + 1
    assert any(k[2] == "_otros" for k in pp._series)


def test_emit_summary_es_json_sin_contenido(monkeypatch, caplog):
    _on(monkeypatch)
    pp.observe("lock.wait", 12, "save_corpus_and_user_message")
    pp.count("gif.cache", "hit")
    with caplog.at_level(logging.INFO, logger="purgito.perf"):
        pp.emit_summary(300)
    line = [r.getMessage() for r in caplog.records if "perf_summary" in r.getMessage()][
        0
    ]
    data = json.loads(line.split(" ", 1)[1])
    assert data["window_s"] == 300
    assert {r["name"] for r in data["rows"]} == {"lock.wait", "gif.cache"}


def test_slow_limita_la_frecuencia(monkeypatch, caplog):
    _on(monkeypatch)
    with caplog.at_level(logging.WARNING, logger="purgito.perf"):
        for _ in range(5):
            pp.slow("loop.lag", 500, 100)
    assert len([r for r in caplog.records if "perf.slow" in r.getMessage()]) == 1


def test_prometheus_collector(monkeypatch):
    from prometheus_client import CollectorRegistry, generate_latest

    _on(monkeypatch)
    pp.observe("markov.build", 30, "grande")
    pp.count("gif.cache", "miss")
    reg = CollectorRegistry()
    reg.register(pp.PerfCollector())
    text = generate_latest(reg).decode()
    assert (
        'purgito_perf_stage_seconds_bucket{label="grande",le="0.05",stage="markov.build"} 1.0'
        in text
    )
    assert 'purgito_perf_events_total{label="miss",name="gif.cache"} 1.0' in text


def test_sampler_mide_lag_del_loop(monkeypatch):
    monkeypatch.setattr(pp, "_SAMPLE_INTERVAL", 0.02)
    _on(monkeypatch, "loop")

    async def main():
        pp.start_sampler()
        await asyncio.sleep(0.1)
        time.sleep(0.15)  # bloquea el loop a propósito
        await asyncio.sleep(0.1)
        await pp.stop_sampler()

    asyncio.run(main())
    row = next(r for r in pp.summary() if r["name"] == "loop.lag")
    assert row["max"] >= 100


def test_executor_run_sin_sondas_ni_pools_es_to_thread():
    async def main():
        return await executors.run("ytdlp", "x", lambda a, b=0: a + b, 1, b=2)

    assert asyncio.run(main()) == 3
    assert executors._pools == {}


def test_executor_mide_espera_y_ejecucion(monkeypatch):
    _on(monkeypatch, "executor")

    async def main():
        loop = asyncio.get_running_loop()
        # satura el pool por defecto para provocar cola
        import concurrent.futures as cf

        loop.set_default_executor(cf.ThreadPoolExecutor(max_workers=1))
        a = asyncio.create_task(executors.run(None, "lento", time.sleep, 0.15))
        await asyncio.sleep(0.02)
        b = asyncio.create_task(executors.run(None, "cola", lambda: 1))
        await asyncio.gather(a, b)

    asyncio.run(main())
    rows = {(r["name"], r["label"]): r for r in pp.summary()}
    assert rows[("executor.wait", "cola")]["max"] >= 100
    assert rows[("executor.run", "lento")]["max"] >= 100


def test_executor_dedicado_aisla_pools(monkeypatch):
    monkeypatch.setenv("PERF_EXECUTORS", "1")
    monkeypatch.setenv("EXECUTOR_YTDLP_THREADS", "1")
    names = []

    def who():
        names.append(threading.current_thread().name)

    async def main():
        await executors.run("ytdlp", "dl", who)
        await executors.run(None, "otro", who)

    asyncio.run(main())
    assert names[0].startswith("purgito-ytdlp")
    assert not names[1].startswith("purgito-ytdlp")


def test_executor_propaga_contexto_y_excepciones(monkeypatch):
    import contextvars

    _on(monkeypatch, "executor")
    var = contextvars.ContextVar("v", default=0)

    def leer():
        return var.get()

    def falla():
        raise ValueError("x")

    async def main():
        var.set(7)
        assert await executors.run(None, "ctx", leer) == 7
        with pytest.raises(ValueError):
            await executors.run(None, "err", falla)

    asyncio.run(main())


def test_http_probe_mide_y_cuenta_errores(monkeypatch):
    import discord.http as dh

    _on(monkeypatch, "http")
    calls = []

    async def fake(self, route, *a, **k):
        calls.append(route.path)
        if route.method == "DELETE":
            raise RuntimeError("boom")
        return {"ok": 1}

    original = dh.HTTPClient.request
    monkeypatch.setattr(dh.HTTPClient, "request", fake)
    pp._http_installed = False
    pp.install_http_probe()

    async def main():
        client = object.__new__(dh.HTTPClient)
        await client.request(
            dh.Route("POST", "/channels/{channel_id}/messages", channel_id=111111111111)
        )
        with pytest.raises(RuntimeError):
            await client.request(
                dh.Route(
                    "DELETE",
                    "/channels/{channel_id}/messages/{message_id}",
                    channel_id=1,
                    message_id=2,
                )
            )

    asyncio.run(main())
    rows = pp.summary()
    labels = {r["label"] for r in rows if r["name"] == "http.request"}
    assert "post /channels/{channel_id}/messages" in labels
    assert any(
        r["name"] == "http.error" and r["label"].startswith("runtimeerror")
        for r in rows
    )
    assert not any("111111111111" in r["label"] for r in rows)
    assert original is not None


def test_ratelimit_handler_cuenta_sin_guardar_texto(monkeypatch):
    _on(monkeypatch, "http")
    logger = logging.getLogger("discord.http")
    logger.warning(
        "We are being rate limited. %s %s responded with 429. Retrying in %.2f seconds.",
        "POST",
        "https://discord.com/api/v10/channels/123456789012/messages",
        1.5,
    )
    rows = pp.summary()
    wait = next(r for r in rows if r["name"] == "http.ratelimit_wait")
    assert 1000 <= wait["max"] <= 1600
    assert any(r["name"] == "http.ratelimit" for r in rows)
    assert not any("123456789012" in json.dumps(r) for r in rows)


def test_r2_config_por_defecto_identica_y_con_timeouts_opt_in(monkeypatch):
    from botocore.config import Config

    import r2

    for v in ("R2_CONNECT_TIMEOUT", "R2_READ_TIMEOUT", "R2_MAX_ATTEMPTS"):
        monkeypatch.delenv(v, raising=False)
    base = r2._client_config(Config)
    assert base.signature_version == "s3v4"
    assert base.connect_timeout == Config().connect_timeout  # 60 s de botocore
    assert base.read_timeout == Config().read_timeout
    monkeypatch.setenv("R2_CONNECT_TIMEOUT", "5")
    monkeypatch.setenv("R2_READ_TIMEOUT", "20")
    monkeypatch.setenv("R2_MAX_ATTEMPTS", "3")
    cfg = r2._client_config(Config)
    assert (cfg.connect_timeout, cfg.read_timeout) == (5.0, 20.0)
    assert cfg.retries == {"max_attempts": 3, "mode": "standard"}
    monkeypatch.setenv("R2_CONNECT_TIMEOUT", "basura")
    assert r2._client_config(Config).connect_timeout == Config().connect_timeout


def test_perf_report_fusiona_ventanas_y_compara(monkeypatch, tmp_path, capsys):
    import importlib.util
    import pathlib

    spec = importlib.util.spec_from_file_location(
        "perf_report",
        pathlib.Path(__file__).resolve().parent.parent / "scripts" / "perf_report.py",
    )
    rep = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(rep)

    monkeypatch.setenv("PERF_PROBES", "gif")
    pp.refresh_flags()
    lines = []
    for ts, vals in (
        ("2026-11-10T10:00:00", [100] * 50),
        ("2026-11-10T10:05:00", [100] * 40 + [4000] * 10),
        ("2026-11-12T10:00:00", [100] * 50),
    ):
        pp.reset()
        for v in vals:
            pp.observe("gif.total", v)
        import json as _j

        rows = pp.summary()
        lines.append(
            f"{ts}+0000 host bot[1]: perf_summary "
            + _j.dumps({"window_s": 300, "part": 0, "rows": rows})
        )
    lines.append("2026-11-10T10:00:00 basura sin json")
    # periodo "antes": 2 ventanas fusionadas = 100 muestras, 10 % lentas
    before = rep.merge(rep.parse(lines, None, "2026-11-11T00:00"))
    assert before[0]["n"] == 100 and before[0]["p95"] > 2000 and before[0]["p50"] <= 200
    after = rep.merge(rep.parse(lines, "2026-11-11T00:00", None))
    assert after[0]["n"] == 50 and after[0]["p95"] < 200
    out = rep.compare(before, after)
    assert "gif.total" in out and "-" in out.splitlines()[-1]


def test_cuantil_nunca_supera_el_maximo_observado():
    h = pp._Hist(pp.MS_BOUNDS)
    for v in (25, 26, 27, 30, 33.9):  # todos en la cubeta (20, 50]
        h.observe(v)
    for q in (0.5, 0.95, 0.99):
        assert pp.quantile(h.counts, h.bounds, q, h.vmax) <= 33.9
