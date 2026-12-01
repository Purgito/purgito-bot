"""Caché de bytes de GIFs acotada por BYTES y TIEMPO + vuelo único (OPT-IN).

Hoy `_LRUGifCache(128)` cuenta entradas, no bytes: 128 GIFs de hasta
`MAX_GIF_DOWNLOAD_BYTES` (8 MiB) son hasta 1 GiB en un proceso con 6 GiB de RAM
compartidos con PostgreSQL, y nada caduca. Con `PERF_GIF_CACHE=1`:
  * tope total `GIF_CACHE_MAX_BYTES` (64 MiB por defecto) y por pieza
    `GIF_CACHE_MAX_ITEM_BYTES` (4 MiB);
  * caducidad `GIF_CACHE_TTL_SECONDS` (1800 s): los bytes de un GIF que se borró
    (retención, baja del servidor, auto-borrado) no sobreviven más de ese plazo;
    y como la selección SIEMPRE parte de las filas vivas de la base, una entrada
    huérfana nunca se sirve antes de caducar;
  * descargas simultáneas de la misma clave comparten una sola petición.
Se enciende/apaga en caliente (ver `perf_probes.feature("gif_cache")`).
La caché es global y direccionada por contenido/URL: no contiene ids ni datos
de personas, solo los bytes públicos del GIF.
"""

from __future__ import annotations

import asyncio
import os
import time
from collections import OrderedDict

import perf_probes


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, "") or default)
    except ValueError:
        return default


def enabled() -> bool:
    return perf_probes.feature("gif_cache")


class ByteTTLCache:
    def __init__(
        self,
        max_bytes: int,
        ttl: float,
        max_item: int | None = None,
        clock=time.monotonic,
    ):
        self.max_bytes = max_bytes
        self.ttl = ttl
        self.max_item = max_item if max_item is not None else max_bytes
        self._clock = clock
        self._data: OrderedDict[str, tuple[bytes, float]] = OrderedDict()
        self.bytes = 0
        self.evictions = 0
        self.expired = 0

    def __len__(self) -> int:
        return len(self._data)

    def _drop(self, key: str) -> None:
        val, _ = self._data.pop(key)
        self.bytes -= len(val)

    def get(self, key: str) -> bytes | None:
        item = self._data.get(key)
        if item is None:
            return None
        val, stamp = item
        if self._clock() - stamp > self.ttl:
            self._drop(key)
            self.expired += 1
            return None
        self._data.move_to_end(key)
        return val

    def set(self, key: str, val: bytes) -> None:
        size = len(val)
        if size > self.max_item or size > self.max_bytes:
            return
        if key in self._data:
            self._drop(key)
        while self._data and self.bytes + size > self.max_bytes:
            oldest = next(iter(self._data))
            self._drop(oldest)
            self.evictions += 1
        self._data[key] = (val, self._clock())
        self.bytes += size

    def clear(self) -> None:
        self._data.clear()
        self.bytes = 0


def make_bounded() -> ByteTTLCache:
    return ByteTTLCache(
        max_bytes=_env_int("GIF_CACHE_MAX_BYTES", 64 * 1024 * 1024),
        ttl=_env_int("GIF_CACHE_TTL_SECONDS", 1800),
        max_item=_env_int("GIF_CACHE_MAX_ITEM_BYTES", 4 * 1024 * 1024),
    )


class SwitchableCache:
    """Misma interfaz get/set/clear que la caché de siempre. Con la optimización
    `gif_cache` apagada delega en la caché LEGACY (128 entradas, sin caducidad:
    comportamiento actual); encendida, en la acotada por bytes+TTL. Al apagarla se
    descarta la acotada (libera memoria) y se vuelve a la legacy: rollback sin reinicio."""

    def __init__(self, legacy):
        self.legacy = legacy
        self._bounded: ByteTTLCache | None = None

    def active(self):
        if enabled():
            if self._bounded is None:
                self._bounded = make_bounded()
            return self._bounded
        if self._bounded is not None:
            self._bounded = None
        return self.legacy

    def get(self, key: str):
        return self.active().get(key)

    def set(self, key: str, val: bytes) -> None:
        self.active().set(key, val)

    def clear(self) -> None:
        self.legacy.clear()
        if self._bounded is not None:
            self._bounded.clear()


_inflight: dict = {}


async def single_flight(key, factory):
    """Una sola ejecución de `factory()` por `key` a la vez; el resto espera su
    resultado. Si el primero se cancela, la tarea sigue para los demás."""
    task = _inflight.get(key)
    if task is None:
        task = asyncio.ensure_future(factory())
        _inflight[key] = task
        task.add_done_callback(lambda t, k=key: _inflight.pop(k, None))
        # evita "exception was never retrieved" si nadie más la espera
        task.add_done_callback(lambda t: t.cancelled() or t.exception())
    return await asyncio.shield(task)
