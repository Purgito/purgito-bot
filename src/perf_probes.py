"""Sondas de rendimiento ligeras (PERF_PROBES). APAGADAS por defecto.

Objetivo: poder demostrar con números dónde se va el tiempo (event loop, hilos,
`db_lock`, etapas de Markov/GIFs/`!dl`, HTTP a Discord) y comparar antes/después
de cada optimización, sin infraestructura nueva.

Qué mide: SOLO duraciones, tamaños y contadores agregados en histogramas de
cubetas fijas. Nunca guarda ni registra contenido de mensajes, URLs, ids de
usuarios/servidores, nombres de archivo ni credenciales. Las etiquetas son
conjuntos cerrados puestos por el código que llama; aun así `_safe_label`
enmascara cualquier racha de 6+ dígitos (un id que se colara) y el número de
series está acotado (`_MAX_SERIES`).

Cómo se activa (por grupos; sin reiniciar el bot salvo la primera vez que se
despliega el código):
  * variable de entorno `PERF_PROBES=1` (todos los grupos) o `PERF_PROBES=loop,lock`
  * o crear el archivo `PERF_PROBES_FLAG_FILE` (por defecto `data/perf_probes.flag`;
    vacío = todos los grupos, o una lista de grupos). Se relee cada 5 s: borrar el
    archivo apaga las sondas al instante.
Grupos: loop, executor, lock, message, markov, gif, dl, http, deliver.

Coste medido (scripts de lab/overhead_bench.py, CPython 3.13): apagadas ≈0,1-0,2 µs
por punto de medición y un único despertar del muestreador cada 5 s; encendidas
≈0,5 µs por observación; `executors.run` añade ≈1-4 µs a un `asyncio.to_thread`.
Memoria: < 100 KiB (≤ 300 series de 22 contadores).

Salida: (1) métricas Prometheus `purgito_perf_*` en el registro existente
(/metrics); (2) una línea JSON `perf_summary` en el log cada
`PERF_PROBES_SUMMARY_SECONDS` (300) con p50/p95/p99 de la VENTANA, que es lo
que usa `scripts/perf_report.py` para comparar fases.
"""

from __future__ import annotations

import asyncio
import bisect
import functools
import json
import logging
import os
import re
import sys
import time

log = logging.getLogger("purgito.perf")

ALL_GROUPS = frozenset(
    {"loop", "executor", "lock", "message", "markov", "gif", "dl", "http", "deliver"}
)

# Cubetas fijas (ms). Cubren desde "gratis" (0,5 ms) hasta el timeout de 30 s y
# alinean con las de Studio (25…30000) para poder cruzar ambas fuentes.
MS_BOUNDS = (
    0.5, 1, 2, 5, 10, 20, 50, 100, 200, 300, 500, 750,
    1000, 1500, 2000, 2500, 3500, 5000, 7500, 10000, 30000,
)  # fmt: skip
KIB_BOUNDS = (16, 64, 256, 512, 1024, 2048, 4096, 8192, 16384)
COUNT_BOUNDS = (0, 1, 2, 4, 8, 16, 32, 64, 128)
_BOUNDS = {"ms": MS_BOUNDS, "kib": KIB_BOUNDS, "n": COUNT_BOUNDS}

_MAX_SERIES = 300
_MAX_LABEL = 64
_DIGITS_RE = re.compile(r"\d{6,}")
_LABEL_BAD_RE = re.compile(r"[^a-z0-9_.:/{}\- ]")

# Estado global. `_groups` vacío = apagado. Se reemplaza entero (nunca se muta),
# así leerlo desde cualquier hilo es seguro.
_groups: frozenset = frozenset()
_env_groups: frozenset = frozenset()
_series: dict = {}
_counters: dict = {}
_gauges: dict = {}
_slow_last: dict = {}
_prev: dict = {}
_prev_t: float = 0.0


# --------------------------------------------------------------------------
# Activación
# --------------------------------------------------------------------------
def parse_groups(raw: str | None) -> frozenset:
    """'' / '1' / 'all' / 'true' -> todos; 'loop,lock' -> esos; '0'/'off' -> ninguno."""
    if raw is None:
        return frozenset()
    text = raw.strip().lower()
    if text in ("0", "off", "false", "no"):
        return frozenset()
    if text in ("", "1", "all", "true", "yes", "on"):
        return ALL_GROUPS
    chosen = {g.strip() for g in re.split(r"[,\s]+", text) if g.strip()}
    return frozenset(chosen & ALL_GROUPS)


def flag_file_path() -> str:
    return os.environ.get("PERF_PROBES_FLAG_FILE", "data/perf_probes.flag")


def refresh_flags() -> frozenset:
    """Recalcula los grupos activos desde el entorno y el archivo-interruptor."""
    global _groups, _env_groups
    env_raw = os.environ.get("PERF_PROBES")
    _env_groups = parse_groups(env_raw) if env_raw not in (None, "") else frozenset()
    groups = set(_env_groups)
    try:
        with open(flag_file_path(), encoding="utf-8") as f:
            groups |= parse_groups(f.read(256))
    except OSError:
        pass
    global _features
    feats = _read_features_file()
    if feats != _features:
        _features = feats
        log.info(
            "perf_probes: optimizaciones por archivo = %s",
            ",".join(sorted(feats)) or "(ninguna)",
        )
    new = frozenset(groups)
    if new != _groups:
        was_on = bool(_groups)
        _groups = new
        log.info(
            "perf_probes: grupos activos = %s",
            ",".join(sorted(new)) or "(apagado)",
        )
        if new and not was_on:
            _attach_http_log_handler()
            install_http_probe()
        elif not new:
            _detach_http_log_handler()
    return _groups


# Interruptores de OPTIMIZACIONES (todas apagadas por defecto). Se encienden con la
# variable de entorno (fija hasta reiniciar) o poniendo el nombre en el archivo
# `PERF_FEATURES_FLAG_FILE` (por defecto `data/perf_features.flag`, uno por línea o
# separados por comas; se relee cada 5 s: quitar la línea revierte SIN reiniciar).
FEATURES = {
    "gif_cache": "PERF_GIF_CACHE",
    "gif_async_health": "PERF_GIF_ASYNC_HEALTH",
    "gif_prefetch": "PERF_GIF_PREFETCH",
    "trim_outside_lock": "PERF_TRIM_OUTSIDE_LOCK",
    "dedicated_executors": "PERF_EXECUTORS",
}
_TRUE = ("1", "true", "yes", "on")
_features: frozenset = frozenset()


def features_file_path() -> str:
    return os.environ.get("PERF_FEATURES_FLAG_FILE", "data/perf_features.flag")


def _read_features_file() -> frozenset:
    try:
        with open(features_file_path(), encoding="utf-8") as f:
            text = f.read(1024)
    except OSError:
        return frozenset()
    names = set()
    for line in text.splitlines():
        line = line.split("#", 1)[0]
        names.update(t.strip().lower() for t in re.split(r"[,\s]+", line) if t.strip())
    return frozenset(names & FEATURES.keys())


def feature(name: str) -> bool:
    """¿Está encendida la optimización `name`? (archivo-interruptor o variable de entorno)."""
    if name in _features:
        return True
    env = FEATURES.get(name)
    return bool(env) and os.environ.get(env, "").strip().lower() in _TRUE


def enabled(group: str) -> bool:
    return group in _groups


def any_enabled() -> bool:
    return bool(_groups)


# --------------------------------------------------------------------------
# Almacenamiento agregado
# --------------------------------------------------------------------------
class _Hist:
    __slots__ = ("bounds", "counts", "n", "total", "vmax")

    def __init__(self, bounds: tuple):
        self.bounds = bounds
        self.counts = [0] * (len(bounds) + 1)
        self.n = 0
        self.total = 0.0
        self.vmax = 0.0

    def observe(self, v: float) -> None:
        self.counts[bisect.bisect_left(self.bounds, v)] += 1
        self.n += 1
        self.total += v
        if v > self.vmax:
            self.vmax = v


def quantile(counts: list, bounds: tuple, q: float, vmax: float) -> float:
    """Cuantil estimado por interpolación lineal dentro de la cubeta. Resolución =
    ancho de la cubeta (documentado en el informe); la última cubeta (+Inf) usa el
    máximo observado."""
    total = sum(counts)
    if total <= 0:
        return 0.0
    rank = q * total
    cum = 0
    for i, c in enumerate(counts):
        if c and cum + c >= rank:
            lo = bounds[i - 1] if i > 0 else 0.0
            hi = bounds[i] if i < len(bounds) else max(vmax, lo)
            frac = (rank - cum) / c
            est = lo + (hi - lo) * frac
            # Nunca por encima del máximo observado (la interpolación dentro de la
            # cubeta puede sobrepasarlo cuando casi todo cae en una cubeta ancha).
            return min(est, vmax) if vmax > 0 else est
        cum += c
    return vmax


def _safe_label(label: str) -> str:
    if not label:
        return ""
    s = _LABEL_BAD_RE.sub("_", str(label).lower()[:_MAX_LABEL])
    return _DIGITS_RE.sub("#", s)


def _hist(kind: str, name: str, label: str) -> _Hist:
    key = (kind, name, label)
    h = _series.get(key)
    if h is None:
        if len(_series) >= _MAX_SERIES:
            key = (kind, name, "_otros")
            h = _series.get(key)
            if h is not None:
                return h
        h = _series[key] = _Hist(_BOUNDS[kind])
    return h


def observe(name: str, ms: float, label: str = "") -> None:
    """Duración en ms. Solo desde el hilo del event loop."""
    if name.partition(".")[0] not in _groups:
        return
    _hist("ms", name, _safe_label(label)).observe(ms)


def observe_kib(name: str, nbytes: int, label: str = "") -> None:
    if name.partition(".")[0] not in _groups:
        return
    _hist("kib", name, _safe_label(label)).observe(nbytes / 1024)


def observe_n(name: str, value: int, label: str = "") -> None:
    if name.partition(".")[0] not in _groups:
        return
    _hist("n", name, _safe_label(label)).observe(value)


def count(name: str, label: str = "", n: int = 1) -> None:
    if name.partition(".")[0] not in _groups:
        return
    key = (name, _safe_label(label))
    if key not in _counters and len(_counters) >= _MAX_SERIES:
        key = (name, "_otros")
    _counters[key] = _counters.get(key, 0) + n


def set_gauge(name: str, value: float) -> None:
    if name.partition(".")[0] not in _groups:
        return
    _gauges[name] = value


def slow(name: str, ms: float, threshold_ms: float, label: str = "") -> None:
    """Línea de log (como mucho 1/s por nombre) cuando algo supera el umbral.
    Solo nombre de etapa + etiqueta cerrada + duración: nada de contenido."""
    if ms < threshold_ms or name.partition(".")[0] not in _groups:
        return
    now = time.monotonic()
    if now - _slow_last.get(name, 0.0) < 1.0:
        return
    _slow_last[name] = now
    log.warning("perf.slow %s label=%s ms=%.0f", name, _safe_label(label), ms)


class _Noop:
    __slots__ = ()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


_NOOP = _Noop()


class _Stage:
    __slots__ = ("name", "label", "t0")

    def __init__(self, name: str, label: str):
        self.name = name
        self.label = label
        self.t0 = time.perf_counter()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        observe(self.name, (time.perf_counter() - self.t0) * 1000, self.label)
        return False


def stage(name: str, label: str = ""):
    """`with perf_probes.stage("gif.fetch", "r2"): ...` -> histograma de ms.
    Apagado devuelve un singleton sin estado (sin asignaciones)."""
    if name.partition(".")[0] not in _groups:
        return _NOOP
    return _Stage(name, label)


# --------------------------------------------------------------------------
# Resúmenes por ventana
# --------------------------------------------------------------------------
def summary(reset_window: bool = True) -> list[dict]:
    """Filas {kind,name,label,n,mean,p50,p95,p99,max} de la VENTANA desde el último
    resumen. Los contadores van como kind='count' con su delta."""
    global _prev, _prev_t
    rows: list[dict] = []
    new_prev: dict = {}
    for key, h in _series.items():
        counts = list(h.counts)
        base = _prev.get(key)
        if base is None:
            delta, dn, dtot = counts, h.n, h.total
        else:
            delta = [a - b for a, b in zip(counts, base[0])]
            dn, dtot = h.n - base[1], h.total - base[2]
        new_prev[key] = (counts, h.n, h.total)
        if dn <= 0:
            continue
        kind, name, label = key
        vmax = h.vmax
        rows.append(
            {
                "kind": kind,
                "name": name,
                "label": label,
                "n": dn,
                "mean": round(dtot / dn, 2),
                "p50": round(quantile(delta, h.bounds, 0.50, vmax), 1),
                "p95": round(quantile(delta, h.bounds, 0.95, vmax), 1),
                "p99": round(quantile(delta, h.bounds, 0.99, vmax), 1),
                "max": round(vmax, 1),
                # Conteos por cubeta de la ventana: permite fusionar ventanas y
                # recalcular p50/p95/p99 EXACTOS del periodo (los percentiles no se
                # pueden promediar). Ver scripts/perf_report.py.
                "b": delta,
            }
        )
    for key, value in _counters.items():
        base = _prev.get(("c",) + key, (0,))[0]
        new_prev[("c",) + key] = (value,)
        if value - base > 0:
            rows.append(
                {
                    "kind": "count",
                    "name": key[0],
                    "label": key[1],
                    "n": value - base,
                }
            )
    for name, value in _gauges.items():
        rows.append({"kind": "gauge", "name": name, "label": "", "n": value})
    if reset_window:
        _prev = new_prev
        _prev_t = time.monotonic()
    rows.sort(key=lambda r: (r["name"], r["label"]))
    return rows


def emit_summary(window_s: float) -> None:
    """Escribe el resumen de la ventana en el log, en líneas JSON de ≤ 25 filas."""
    rows = summary()
    if not rows:
        return
    for i in range(0, len(rows), 25):
        log.info(
            "perf_summary %s",
            json.dumps(
                {
                    "window_s": round(window_s),
                    "part": i // 25,
                    "rows": rows[i : i + 25],
                },
                separators=(",", ":"),
            ),
        )


def reset() -> None:
    """Solo para tests."""
    global _prev, _prev_t
    _series.clear()
    _counters.clear()
    _gauges.clear()
    _slow_last.clear()
    _prev = {}
    _prev_t = 0.0


# --------------------------------------------------------------------------
# Muestreador: lag del event loop, cola del executor, interruptor y resumen
# --------------------------------------------------------------------------
_sampler_task: asyncio.Task | None = None
_SAMPLE_INTERVAL = 0.25
_IDLE_INTERVAL = 5.0


def _executor_depth(loop: asyncio.AbstractEventLoop):
    ex = getattr(loop, "_default_executor", None)
    if ex is None:
        return None
    try:
        return ex._work_queue.qsize(), len(ex._threads), ex._max_workers
    except Exception:
        return None


async def _sampler() -> None:
    loop = asyncio.get_running_loop()
    summary_every = float(os.environ.get("PERF_PROBES_SUMMARY_SECONDS", "300"))
    last_flag = 0.0
    last_summary = time.monotonic()
    expected = None
    while True:
        interval = _SAMPLE_INTERVAL if _groups else _IDLE_INTERVAL
        await asyncio.sleep(interval)
        now = time.monotonic()
        if expected is not None and "loop" in _groups and interval == _SAMPLE_INTERVAL:
            lag = max(0.0, (now - expected) * 1000)
            observe("loop.lag", lag)
            slow("loop.lag", lag, 100.0)
        expected = now + (_SAMPLE_INTERVAL if _groups else _IDLE_INTERVAL)
        if now - last_flag >= 5.0:
            last_flag = now
            refresh_flags()
            if "executor" in _groups:
                depth = _executor_depth(loop)
                if depth is None:
                    count("executor.introspection_unavailable")
                else:
                    qsize, threads, maxw = depth
                    observe_n("executor.queue_depth", qsize)
                    set_gauge("executor.threads", threads)
                    set_gauge("executor.max_workers", maxw)
        if _groups and now - last_summary >= summary_every:
            emit_summary(now - last_summary)
            last_summary = now


def start_sampler() -> None:
    """Idempotente. Llamar desde setup_hook (dentro del loop)."""
    global _sampler_task
    refresh_flags()
    if _sampler_task is None or _sampler_task.done():
        _sampler_task = asyncio.get_running_loop().create_task(
            _sampler(), name="perf-probes-sampler"
        )


async def stop_sampler() -> None:
    global _sampler_task
    task, _sampler_task = _sampler_task, None
    if task is not None:
        task.cancel()
        try:
            await task
        except (asyncio.CancelledError, Exception):
            pass


# --------------------------------------------------------------------------
# HTTP hacia Discord: duración por ruta (plantilla, nunca la URL), errores,
# rate limits (nº y espera) -- sin parchear nada salvo un envoltorio de
# `HTTPClient.request` que no hace nada con el grupo "http" apagado.
# --------------------------------------------------------------------------
_http_installed = False
_rl_handler: logging.Handler | None = None
_RETRY_RE = re.compile(r"Retrying in ([0-9.]+) seconds")


def _route_label(route) -> str:
    try:
        return f"{route.method} {route.path}"
    except Exception:
        return "desconocida"


def install_http_probe() -> bool:
    global _http_installed
    if _http_installed:
        return True
    try:
        import discord.http as dh
    except Exception:  # pragma: no cover
        return False
    original = dh.HTTPClient.request
    if getattr(original, "_perf_wrapped", False):
        _http_installed = True
        return True

    @functools.wraps(original)
    async def request(self, route, *args, **kwargs):
        if "http" not in _groups:
            return await original(self, route, *args, **kwargs)
        label = _route_label(route)
        t0 = time.perf_counter()
        try:
            return await original(self, route, *args, **kwargs)
        except BaseException as exc:
            status = getattr(exc, "status", None) or type(exc).__name__
            count("http.error", f"{status} {label}")
            raise
        finally:
            ms = (time.perf_counter() - t0) * 1000
            observe("http.request", ms, label)
            slow("http.request", ms, 2500.0, label)

    request._perf_wrapped = True  # type: ignore[attr-defined]
    dh.HTTPClient.request = request  # type: ignore[method-assign]
    _http_installed = True
    return True


def uninstall_http_probe() -> None:
    """Para tests: restaura el método original."""
    global _http_installed
    try:
        import discord.http as dh
    except Exception:  # pragma: no cover
        return
    current = dh.HTTPClient.request
    original = getattr(current, "__wrapped__", None)
    if getattr(current, "_perf_wrapped", False) and original is not None:
        dh.HTTPClient.request = original  # type: ignore[method-assign]
    _http_installed = False


class _RateLimitHandler(logging.Handler):
    """Cuenta los 429 de discord.http y la espera que impusieron. No guarda el
    mensaje (lleva método+URL con ids): solo extrae el número de segundos."""

    def emit(self, record: logging.LogRecord) -> None:
        if "http" not in _groups:
            return
        try:
            text = record.getMessage()
            if "rate limited" not in text and "rate limit" not in text:
                return
            glob = "Global" in text
            count("http.ratelimit", "global" if glob else "route")
            m = _RETRY_RE.search(text)
            if m:
                observe("http.ratelimit_wait", float(m.group(1)) * 1000)
        except Exception:  # un handler de log jamás debe romper al bot
            pass


def _attach_http_log_handler() -> None:
    global _rl_handler
    if _rl_handler is not None:
        return
    _rl_handler = _RateLimitHandler(level=logging.WARNING)
    logging.getLogger("discord.http").addHandler(_rl_handler)


def _detach_http_log_handler() -> None:
    global _rl_handler
    if _rl_handler is not None:
        logging.getLogger("discord.http").removeHandler(_rl_handler)
        _rl_handler = None


def caller_name(depth: int = 2) -> str:
    """Nombre de la función que llama (conjunto cerrado = nombres de funciones del
    código). Solo para etiquetar el sitio de un `async with db_lock`."""
    try:
        return sys._getframe(depth).f_code.co_name
    except Exception:  # pragma: no cover
        return "desconocido"


# --------------------------------------------------------------------------
# Prometheus: un colector propio sobre los mismos agregados (sin duplicar datos)
# --------------------------------------------------------------------------
class PerfCollector:
    def describe(self):
        return []

    def collect(self):
        from prometheus_client.core import (
            CounterMetricFamily,
            GaugeMetricFamily,
            HistogramMetricFamily,
        )

        fams = {
            "ms": HistogramMetricFamily(
                "purgito_perf_stage_seconds",
                "Duración de etapas medidas por las sondas PERF_PROBES",
                labels=["stage", "label"],
            ),
            "kib": HistogramMetricFamily(
                "purgito_perf_size_kib",
                "Tamaños (KiB) medidos por las sondas PERF_PROBES",
                labels=["stage", "label"],
            ),
            "n": HistogramMetricFamily(
                "purgito_perf_depth",
                "Profundidades/conteos medidos por las sondas PERF_PROBES",
                labels=["stage", "label"],
            ),
        }
        for (kind, name, label), h in list(_series.items()):
            scale = 1000.0 if kind == "ms" else 1.0
            buckets, cum = [], 0
            for bound, c in zip(h.bounds, h.counts):
                cum += c
                buckets.append((repr(bound / scale), cum))
            buckets.append(("+Inf", h.n))
            fams[kind].add_metric([name, label], buckets, h.total / scale)
        yield from fams.values()
        counter = CounterMetricFamily(
            "purgito_perf_events",
            "Eventos contados por las sondas PERF_PROBES",
            labels=["name", "label"],
        )
        for (name, label), value in list(_counters.items()):
            counter.add_metric([name, label], value)
        yield counter
        gauge = GaugeMetricFamily(
            "purgito_perf_gauge", "Valores puntuales de las sondas", labels=["name"]
        )
        for name, value in list(_gauges.items()):
            gauge.add_metric([name], value)
        yield gauge
