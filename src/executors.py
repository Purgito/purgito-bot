"""Executors dedicados (OPT-IN: optimización `dedicated_executors`) + medición de espera/ejecución.

Hoy TODO lo bloqueante comparte el ThreadPoolExecutor por defecto (6 hilos con
2 vCPU): Markov, R2, `!dl` (yt-dlp, hasta decenas de segundos), `!gif`/imagefx
(ffmpeg), descargas de GIFs... Un `!dl` lento o una ráfaga de subidas puede
ocupar hilos que necesita una respuesta de chat.

`run(pool, stage, fn, *args)` sustituye a `asyncio.to_thread`:
  * con `dedicated_executors` apagado y sondas apagadas es EXACTAMENTE
    `asyncio.to_thread` (mismo executor, mismo contexto);
  * con las sondas del grupo `executor` mide espera en cola y ejecución por etapa;
  * con la optimización `dedicated_executors` manda el trabajo a un pool propio por clase de carga
    (`ytdlp`, `media`, `r2`), con tamaño fijo, de modo que una clase no puede
    consumir hilos de otra. Markov y el resto siguen en el pool por defecto.
"""

from __future__ import annotations

import asyncio
import contextvars
import os
import time
from concurrent.futures import Executor, ThreadPoolExecutor

import perf_probes

_DEFAULT_SIZES = {"ytdlp": 2, "media": 2, "r2": 3}
_pools: dict[str, ThreadPoolExecutor] = {}


def dedicated_enabled() -> bool:
    return perf_probes.feature("dedicated_executors")


def pool_size(pool: str) -> int:
    raw = os.environ.get(f"EXECUTOR_{pool.upper()}_THREADS", "")
    try:
        n = int(raw)
    except ValueError:
        n = _DEFAULT_SIZES.get(pool, 2)
    return max(1, min(n, 16))


def _pool_for(pool: str | None) -> Executor | None:
    """None = executor por defecto del loop (comportamiento actual)."""
    if not pool or pool not in _DEFAULT_SIZES or not dedicated_enabled():
        return None
    ex = _pools.get(pool)
    if ex is None:
        ex = _pools[pool] = ThreadPoolExecutor(
            max_workers=pool_size(pool), thread_name_prefix=f"purgito-{pool}"
        )
    return ex


def shutdown() -> None:
    """Cierre sin esperar trabajos en curso (el bot se está apagando)."""
    for ex in _pools.values():
        ex.shutdown(wait=False, cancel_futures=True)
    _pools.clear()


async def run(pool: str | None, stage: str, fn, /, *args, **kwargs):
    ex = _pool_for(pool)
    timed = perf_probes.enabled("executor")
    if ex is None and not timed:
        return await asyncio.to_thread(fn, *args, **kwargs)

    loop = asyncio.get_running_loop()
    ctx = contextvars.copy_context()
    submitted = time.perf_counter()
    box = [0.0, 0.0]

    def call():
        box[0] = time.perf_counter()
        try:
            return ctx.run(fn, *args, **kwargs)
        finally:
            box[1] = time.perf_counter()

    try:
        return await loop.run_in_executor(ex, call)
    finally:
        if timed and box[0]:
            wait_ms = (box[0] - submitted) * 1000
            perf_probes.observe("executor.wait", wait_ms, stage)
            perf_probes.observe("executor.run", (box[1] - box[0]) * 1000, stage)
            perf_probes.slow("executor.wait", wait_ms, 250.0, stage)
