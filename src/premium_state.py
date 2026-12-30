"""Servidores premium cargados en memoria.

Vive fuera de cogs/premium.py a propósito: load_extension vuelve a ejecutar ese
módulo, y quien lo importó antes (webapi.py, con el webhook de Polar) se quedaría
con un conjunto distinto al que consulta el bot. Este módulo se carga una sola
vez, así que las dos copias comparten el mismo conjunto: se modifica en el sitio,
nunca se reasigna.
"""

guild_ids: set[int] = set()
