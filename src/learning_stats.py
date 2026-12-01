"""Cálculos del panel «Aprendizaje» (sin base de datos ni Discord).

Todo aquí trabaja con agregados: conteos por día y por canal, nunca con
contenido de mensajes ni con quién ejerció derechos de privacidad.

Semántica temporal (ver docs/PRIVACY.md, sección de retención):
- `created_at` de corpus_messages/user_corpus es la **fecha de aprendizaje**
  (hora UTC en que Purgito guardó el mensaje; no la del mensaje original).
- La retención borra por esa fecha: un mensaje se conserva
  `CORPUS_RETENTION_DAYS` días desde que Purgito lo aprendió.
- La fecha original del mensaje va codificada en su snowflake de Discord
  (`message_id`). De ahí sale el retardo aprendizaje − publicación, que
  separa lo aprendido en vivo (orgánico) de las cargas de historial.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

# Mismo criterio que `if len(corpus) < 50` en generation.build_markov_model.
# Un test (tests/test_learning_stats.py) comprueba que ese literal no cambie
# sin que cambie también esta constante.
MARKOV_MIN_CORPUS = 50

# Retención por defecto (limits.env / db.CORPUS_RETENTION_MIN_DAYS).
DEFAULT_RETENTION_DAYS = 30

# Un mensaje aprendido hasta 5 min después de publicarse se considera
# orgánico (lo recogió el listener en vivo). Más tarde, es carga de historial.
ORGANIC_LAG_SECONDS = 300

# Ventana para la tasa de aprendizaje y mínimos de fiabilidad de la proyección.
RATE_WINDOW_DAYS = 14
MIN_HISTORY_DAYS = 14
MIN_ORGANIC_IN_WINDOW = 20

DISCORD_EPOCH_MS = 1420070400000


def message_created_ms(message_id: int) -> int:
    """Instante de publicación de un mensaje de Discord, en ms Unix (snowflake)."""
    return (int(message_id) >> 22) + DISCORD_EPOCH_MS


def learning_lag_seconds(learned_at: datetime, message_id: int | None) -> float | None:
    """Segundos entre la publicación del mensaje y su aprendizaje (None si no hay id)."""
    if message_id is None:
        return None
    if learned_at.tzinfo is None:
        learned_at = learned_at.replace(tzinfo=timezone.utc)
    return learned_at.timestamp() - message_created_ms(message_id) / 1000.0


def is_organic(lag_seconds: float | None) -> bool:
    return lag_seconds is not None and lag_seconds <= ORGANIC_LAG_SECONDS


def _alive_at(
    daily: dict[date, int], today: date, t: int, retention: int, rate: float
) -> float:
    """Mensajes que seguirían vivos `t` días desde hoy.

    Dos términos: (a) los ya almacenados cuya fecha de aprendizaje + retención
    todavía no ha llegado (los que caducan antes de t se restan); (b) lo que
    se aprenda de aquí a t, con la tasa orgánica, y que solo caduca tras
    `retention` días, así que cuenta entero hasta el horizonte.
    """
    horizon_start = today + timedelta(days=t - retention)
    stored = sum(n for d, n in daily.items() if d >= horizon_start)
    return stored + rate * min(t, retention)


def days_until_below(
    daily: dict[date, int],
    today: date,
    rate: float,
    *,
    threshold: int = MARKOV_MIN_CORPUS,
    retention: int = DEFAULT_RETENTION_DAYS,
) -> int | None:
    """Primer día (0..retention) en que el corpus baja del umbral, o None si no baja."""
    if sum(daily.values()) < threshold and rate <= 0:
        return 0
    for t in range(0, retention + 1):
        if _alive_at(daily, today, t, retention, rate) < threshold:
            return t
    return None


def reliability(
    first_learned: date | None, today: date, organic_in_window: int
) -> tuple[bool, str | None]:
    """¿Hay datos suficientes para proyectar con actividad? Devuelve (ok, motivo_si_no)."""
    if first_learned is None:
        return False, "sin_datos"
    history = (today - first_learned).days
    if history < MIN_HISTORY_DAYS:
        return False, "historial_corto"
    if organic_in_window < MIN_ORGANIC_IN_WINDOW:
        return False, "pocas_inserciones_organicas"
    return True, None


def expiry_schedule(
    daily: dict[date, int],
    today: date,
    *,
    retention: int = DEFAULT_RETENTION_DAYS,
    days: int = 14,
) -> list[dict]:
    """Próximos `days` días con cuántos mensajes caducan cada día (exacto, sale del almacenado)."""
    out = []
    for k in range(days):
        day = today + timedelta(days=k)
        origin = day - timedelta(days=retention)
        out.append({"day": day.isoformat(), "count": daily.get(origin, 0)})
    return out


def build_projection(
    daily: dict[date, int],
    organic_daily: dict[date, int],
    today: date,
    *,
    threshold: int = MARKOV_MIN_CORPUS,
    retention: int = DEFAULT_RETENTION_DAYS,
) -> dict:
    """Bloque de proyección para la API. Solo rellena cifras si son fiables."""
    total = sum(daily.values())
    first = min(daily) if daily else None
    organic_window = sum(
        n for d, n in organic_daily.items() if (today - d).days < RATE_WINDOW_DAYS
    )
    rate = organic_window / RATE_WINDOW_DAYS
    ok, reason = reliability(first, today, organic_window)
    out = {
        "reliable": ok,
        "reason": reason,
        "organic_rate_per_day": round(rate, 2),
        "no_activity": None,
        "with_activity": None,
    }
    if total >= threshold:
        t0 = days_until_below(
            daily, today, 0.0, threshold=threshold, retention=retention
        )
        out["no_activity"] = {
            "days_until_below": t0,
            "below_on": (today + timedelta(days=t0)).isoformat()
            if t0 is not None
            else None,
        }
    if ok:
        t1 = days_until_below(
            daily, today, rate, threshold=threshold, retention=retention
        )
        out["with_activity"] = {
            "days_until_below": t1,
            "below_on": (today + timedelta(days=t1)).isoformat()
            if t1 is not None
            else None,
            "steady_state": round(rate * retention, 1),
        }
    return out
