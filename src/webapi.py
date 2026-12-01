"""API HTTP del bot: webhook de Polar, health check y todo lo que consume el
dashboard de purgito.app.

Este archivo sirve **solo JSON**. Las páginas (landing, docs, perfil,
dashboard) son HTML estático en ``landing/`` que nginx sirve desde disco; acá
no se renderiza ni una etiqueta, salvo la pantalla de error de OAuth.

Bloques:

- ``/webhooks/polar``: Polar avisa altas/bajas de suscripción por acá. Sin este
  endpoint, un pago cobrado nunca activa el premium del servidor.
- ``/health``: monitoreo externo.
- OAuth2 de Discord + sesión: la capa de autenticación de la que dependen todos
  los endpoints con scope de guild (``guild_api`` exige sesión con permiso de
  administrar el guild).
- ``/api/me`` y ``/api/me/guilds``: quién soy y qué servidores administro. Lo
  consumen el navbar de todo el sitio y la lista de servidores de ``/es/perfil``.
- ``/api/server/{guild_id}/…``: configuración por servidor — canales, roles,
  emojis, chat, corpus, reacciones, frases, actualizaciones, estilo del bot,
  estadísticas, GIFs, editor de embeds y premium.
"""

import asyncio
import base64
import hashlib
import io
import json
import logging
import math
import random
import re
import secrets
import time
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Any
from urllib.parse import urlencode, urlparse

import aiohttp
import discord
import generation
import learning_notice
import privacy_requests
import privacy_rights
import regex
from aiohttp import web
from aiohttp_session import get_session, setup as setup_session
from aiohttp_session.cookie_storage import EncryptedCookieStorage
from discord.ext import commands
from polar_sdk import Polar
from polar_sdk.webhooks import (
    WebhookUnknownTypeError,
    WebhookVerificationError,
    validate_event,
)

from config import (
    DASHBOARD_BASE_URL,
    DASHBOARD_ENABLED,
    DISCORD_CLIENT_ID,
    DISCORD_CLIENT_SECRET,
    LANDING_ORIGINS,
    LANDING_URL,
    OBSERVABILITY_TOKEN,
    PERMANENT_PREMIUM_GUILD_IDS,
    POLAR_ACCESS_TOKEN,
    POLAR_PRODUCT_ID_ANNUAL,
    POLAR_PRODUCT_ID_MONTHLY,
    POLAR_SERVER,
    POLAR_WEBHOOK_SECRET,
    SESSION_COOKIE_DOMAIN,
    SESSION_SECRET,
    WEB_PORT,
    env_int,
    get_invite_url,
)
from cogs.chat import simulate_message
from cogs.gifs import (
    HEALTH_CHECK_BATCH,
    MIN_GIFS_PER_GUILD,
    resolve_tenor_gif_url,
    run_gif_health_check,
)
from cogs.premium import is_premium_guild, set_premium, unset_premium
from cogs.rss import resolve_rss_feed
from cogs.twitch import TwitchNotConfigured
from cogs.twitch import is_configured as twitch_is_configured
from cogs.twitch import resolve_twitch_channel
from cogs.updates import check_updates_channel_permissions
from cogs.youtube import resolve_youtube_channel
from tasks import get_task_manager
from db import (
    GLOBAL_EXCLUSION_GUILD_ID,
    build_user_export,
    export_payload,
    get_user_exclusion,
    get_db,
    CHAT_TUNABLES,
    DEFAULT_COMMAND_PREFIX,
    MAX_CUSTOM_PREFIX_LENGTH,
    MAX_TRIGGER_PATTERN,
    TRIGGER_ACTIONS,
    TRIGGER_MATCH_TYPES,
    add_button_action,
    add_channel_trigger,
    add_corpus_channel,
    add_embed_template,
    add_exempt_channel,
    add_exempt_role,
    add_frase_channel,
    add_frase_especial,
    add_frase_pack,
    add_mention_channel,
    add_reaction_to_pool,
    add_rss_sub,
    add_scheduled_announcement,
    add_shared_embed,
    add_spontaneous_channel,
    add_twitch_sub,
    add_youtube_sub,
    assign_pack_to_channel,
    block_gif,
    channel_triggers_limit,
    corpus_channel_limit,
    corpus_total_limit,
    count_audit_action,
    count_corpus_by_channel,
    count_corpus_messages,
    count_corpus_messages_by_day,
    learning_daily_counts,
    learning_first_created_at,
    count_gif_urls,
    count_guild_corpus_messages,
    delete_channel_trigger,
    delete_embed_template,
    delete_server_event,
    delete_frase_especial,
    delete_frase_pack,
    delete_gif_url_by_id,
    delete_recent_corpus,
    embed_template_limit,
    extract_buttons,
    extract_send_options,
    frase_pack_limit,
    frases_limit,
    get_bot_style,
    get_channel_tunables,
    get_chat_settings,
    get_audit_log_users,
    get_corpus_messages,
    get_counters,
    get_embed_template,
    get_effective_chat_settings,
    get_effective_frase_pool,
    get_gif_by_id,
    get_gif_by_url,
    get_guild_prefix,
    get_manager_role,
    get_premium_subscription,
    get_random_gif_candidates,
    get_scheduled_announcement,
    get_scheduled_announcements_quota,
    get_server_event,
    get_shared_embed,
    get_templates_usage_map,
    get_updates_channel,
    gifs_limit,
    is_channel_ignored,
    is_corpus_allowed,
    is_session_revoked,
    list_audit_log_page,
    list_blocked_gifs,
    list_channel_triggers,
    list_corpus_channels,
    list_embed_templates,
    list_scheduled_announcements,
    list_server_events,
    list_excluded_users,
    list_exempt_channels,
    list_exempt_roles,
    list_frase_channels,
    list_frase_packs,
    list_frases_especiales,
    list_gif_senders_by_guild,
    list_gif_senders_summary,
    list_gif_urls,
    list_gifs_by_user,
    list_guild_triggers,
    list_ignored_channels,
    list_mention_channels,
    list_pack_channels,
    list_premium_subscriptions_by_purchaser,
    list_reaction_pool,
    list_rss_subs,
    list_spontaneous_channels,
    list_twitch_subs,
    list_uploaded_images,
    list_youtube_subs,
    log_audit,
    normalize_embeds_json,
    record_uploaded_image,
    remove_corpus_channel,
    remove_exempt_channel,
    remove_exempt_role,
    remove_frase_channel,
    remove_mention_channel,
    remove_reaction_from_pool,
    remove_rss_sub_by_id,
    remove_scheduled_announcement,
    remove_spontaneous_channel,
    remove_twitch_sub_by_id,
    remove_user_exclusion,
    remove_youtube_sub_by_id,
    revoke_session,
    save_gif_url,
    set_bot_style,
    set_channel_tunables,
    set_chat_enabled,
    set_chat_mode,
    set_chat_tunables,
    set_guild_prefix,
    set_manager_role,
    set_rss_mention_role_by_id,
    set_server_event,
    set_updates_channel,
    set_user_exclusion,
    update_scheduled_announcement,
    set_twitch_mention_role_by_id,
    set_youtube_mention_role_by_id,
    top_corpus_contributors,
    unassign_pack_from_channel,
    unblock_gif,
    update_embed_template,
    update_frase_especial,
    update_last_item_id,
    update_last_video_id,
    upsert_premium_subscription,
)
import i18n
from placeholders import (
    EVENT_TYPES,
    _is_valid_http_url,
    extract_variables_from_text,
    get_available_placeholders,
    validate_content_variables,
    validate_variables,
)
from layout_v2 import (
    MAX_FILENAME_LEN,
    assign_button_custom_ids,
    build_layout_view,
    has_file_block,
    iter_buttons,
    validate_layout_v2_payload,
)
from message_options import (
    sanitize_send_options,
    send_kwargs,
    validate_send_options,
    wants_custom_identity,
)
from observability import events as obs_events
from observability import hooks as obs_hooks
from observability import metrics as obs_metrics
from observability import rules as obs_rules
from observability import runtime as obs_runtime
from utils import LRUDict
import learning_stats
from webhook_identity import WebhookIdentityError, send_via_webhook
import r2

log = logging.getLogger(__name__)

# Rate limit por IP de las acciones que escriben o disparan trabajo pesado.
_rate_post: LRUDict = LRUDict(512)
_rate_delete: LRUDict = LRUDict(512)
_rate_gif_verify: LRUDict = LRUDict(512)
_rate_status_search: LRUDict = LRUDict(512)
# Bucket propio en vez de compartir _rate_post: armar la colección de
# reacciones es agregar emojis de a uno en un modal que se queda abierto
# (varios clics seguidos en la misma sesión), no una acción puntual como el
# resto de los POST que comparten _rate_post -- con el límite genérico de 5
# se bloqueaba todo el tiempo sin ser abuso real.
_rate_reacciones: LRUDict = LRUDict(512)
# Sin esto, /auth/callback no tenía ningún límite: cada hit con un `state`
# válido (basta con pedir /auth/login primero, gratis) dispara un POST real a
# discord.com/oauth2/token con nuestro client_id/client_secret. Discord
# ratea ese endpoint por client_id -- un solo atacante en loop podía agotarlo
# y tirar el login de TODOS los guilds que usan este bot, no solo el suyo.
_rate_auth_callback: LRUDict = LRUDict(512)
# /webhooks/polar es público y corre en el mismo proceso que el dashboard:
# cada hit calcula una firma HMAC (barato) pero sigue siendo trabajo en el
# mismo event loop. Límite generoso a propósito -- no debe interferir con
# reintentos legítimos de Polar tras una falla transitoria.
_rate_webhook_polar: LRUDict = LRUDict(512)
# Red de seguridad genérica para @guild_api: de los ~80 endpoints bajo este
# decorador, solo un puñado (amnesia, uploads, checkout, etc.) tenía su
# propio _rate_ok puntual -- el resto nunca se auditó sistemáticamente
# (AUDITORIA_SEGURIDAD.md §6). Este límite vive en el wrapper mismo, así que
# cubre a todos sin tocar cada handler uno por uno; solo aplica a los
# métodos que mutan estado o disparan trabajo (GET queda afuera, son
# lecturas baratas ya protegidas por sesión+permiso de guild, y varias se
# repiten seguido al cargar el dashboard). 60/min es a propósito más laxo
# que cualquier límite específico ya existente (el más alto es 20): nunca
# se dispara antes que uno puntual, solo cubre lo que no tenía ninguno.
_rate_guild_api_write: LRUDict = LRUDict(1024)
_GUILD_API_WRITE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
# user_id -> (expira_monotonic, [guilds con manage_guild]) — cache para no
# golpear a Discord en cada request.
_user_guilds_cache: LRUDict = LRUDict(256)
_runner: web.AppRunner | None = None

_DISCORD_API = "https://discord.com/api"
_ADMINISTRATOR = 1 << 3
_MANAGE_GUILD = 1 << 5
# Ventana en la que un admin recién degradado/expulsado en Discord conserva
# acceso de escritura al dashboard (la revalidación real es contra la API de
# Discord, esto es solo cuánto se confía en la última respuesta). 60s en vez
# de los 300s originales -- suficiente margen frente al rate limit real de
# /users/@me/guilds (~1 req/s por token: un usuario navegando activamente el
# dashboard dispara como mucho una revalidación por minuto, muy por debajo).
_GUILDS_CACHE_TTL = 60.0
_PUBLIC_GETS = ("/health",)

# CSS de /auth/error (único HTML que sirve esta API). Antes vivía como
# atributos style="..." inline en el HTML, pero la CSP global de abajo es
# default-src 'none' sin style-src -- eso bloquea TAMBIÉN los atributos
# style, no solo <script>/<link>, así que la página salía sin ningún color
# ni layout aplicado. Un <style> con hash en vez de 'unsafe-inline' arregla
# la página sin aflojar la CSP para el resto de las respuestas (JSON puro,
# nunca usa estilos).
_AUTH_ERROR_STYLE = (
    "body{background:#0B0C10;color:#EDEAE3;font-family:system-ui,sans-serif;"
    "display:flex;align-items:center;justify-content:center;min-height:100vh;"
    "text-align:center;padding:24px}"
    "h1{color:#8B6EF5}"
    "a{color:#A28BF7}"
)
_AUTH_ERROR_STYLE_HASH = (
    "sha256-"
    + base64.b64encode(hashlib.sha256(_AUTH_ERROR_STYLE.encode()).digest()).decode()
)


def _client_ip(request: web.Request) -> str:
    """IP real del cliente: detrás de Cloudflare + nginx, request.remote es siempre 127.0.0.1.

    Es la clave de bucket de TODOS los _rate_ok() del archivo -- ningún otro
    dato decide qué tan seguido puede pegarle alguien a un endpoint. CF-Connecting-IP
    se prioriza porque, con la config de nginx documentada en DEPLOY.md
    ($remote_addr en vez de $proxy_add_x_forwarded_for para blindar
    X-Forwarded-For contra spoofing), X-Forwarded-For termina siendo la IP de
    borde de Cloudflare -- la misma para miles de visitantes -- y no serviría
    para nada como clave de rate limit.

    Confianza real: quien le hable directo a nginx (sin pasar por Cloudflare)
    puede mandar el CF-Connecting-IP que quiera y este código lo cree, porque
    nginx no lo limpia ni lo verifica -- nada en esta capa puede distinguir
    "esto lo puso Cloudflare" de "esto lo forjó el cliente" una vez que la
    conexión ya pasó por el proxy. Cerrarlo de verdad es un cambio de
    infraestructura (Authenticated Origin Pulls o un allowlist de IPs de
    Cloudflare en nginx, ver DEPLOY.md), no algo resoluble acá.
    """
    return (
        request.headers.get("CF-Connecting-IP")
        or request.headers.get("X-Forwarded-For", "").split(",")[0].strip()
        or request.remote
        or "unknown"
    )


def _route_label(request: web.Request) -> str:
    """Ruta canónica ("/api/guilds/{guild_id}/audit"), no la URL real: acota la
    cardinalidad de métricas y evita ids en las etiquetas. "unmatched" para 404."""
    try:
        resource = request.match_info.route.resource
        return resource.canonical if resource is not None else "unmatched"
    except Exception:
        return "unmatched"


@web.middleware
async def _observability_middleware(
    request: web.Request, handler
) -> web.StreamResponse:
    """Capa más externa: asigna request_id (X-Request-ID de entrada si tiene
    forma segura), lo devuelve en la respuesta y mide requests/duración.
    No toca el cuerpo ni decide nada de la respuesta."""
    rid = obs_events.accept_request_id(request.headers.get("X-Request-ID"))
    token = obs_events.bind_request_id(rid)
    started = time.perf_counter()
    status = 500
    try:
        resp = await handler(request)
        status = resp.status
        resp.headers["X-Request-ID"] = rid
        return resp
    except web.HTTPException as ex:
        status = ex.status
        ex.headers["X-Request-ID"] = rid
        raise
    finally:
        try:
            route = _route_label(request)
            obs_metrics.HTTP_REQUESTS.labels(
                request.method, route, f"{status // 100}xx"
            ).inc()
            obs_metrics.HTTP_DURATION.labels(route).observe(
                time.perf_counter() - started
            )
        except Exception:
            pass
        obs_events.reset_request_id(token)


@web.middleware
async def _security_headers_middleware(
    request: web.Request, handler
) -> web.StreamResponse:
    """Cabeceras defensivas para toda respuesta: esto es una API JSON pura,
    nunca debería terminar embebida en un frame ni interpretada como HTML."""
    try:
        resp = await handler(request)
    except web.HTTPException as ex:
        # web.HTTPFound/HTTPException son excepciones Y Response a la vez.
        # Sin este except, un `raise web.HTTPFound(...)` (todo /auth/login,
        # /auth/callback y /auth/logout) se propaga por encima de este
        # middleware en vez de pasar por `resp = await handler(...)` --
        # confirmado con un servidor aiohttp mínimo -- y esas respuestas
        # salen sin ninguna cabecera de las de abajo, Server real de aiohttp
        # incluido.
        resp = ex
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["X-Frame-Options"] = "DENY"
    resp.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    resp.headers["Content-Security-Policy"] = (
        f"default-src 'none'; style-src '{_AUTH_ERROR_STYLE_HASH}'; "
        "frame-ancestors 'none'"
    )
    # aiohttp manda "Python/3.x aiohttp/3.x" acá con headers.setdefault(...) --
    # solo pisa si el header ya está seteado, así que hay que setearlo con
    # ALGO para que gane. Sin esto, cada respuesta (incluidos los errores)
    # anuncia la versión exacta de Python y de aiohttp corriendo en
    # producción: reconocimiento gratis para buscar CVEs puntuales, sin
    # aportarle nada al usuario real.
    resp.headers["Server"] = "Purgito"
    # GET /api/* siempre es por-sesión (config de guild, stats, tokens de
    # share): con Cloudflare delante, sin esto un GET sin Cache-Control
    # propio (la mayoría de los ~25 endpoints de /api/server/{guild_id}/...)
    # queda a merced de la política de caché default del proxy -- el mismo
    # motivo por el que /api/me y /api/me/guilds ya lo seteaban a mano.
    # setdefault: no pisa un Cache-Control más específico que un handler
    # puntual ya haya puesto.
    if request.path.startswith("/api/") and request.method == "GET":
        resp.headers.setdefault("Cache-Control", "no-store")
    return resp


@web.middleware
async def _cors_middleware(request: web.Request, handler) -> web.StreamResponse:
    origin = request.headers.get("Origin", "")
    if request.method == "OPTIONS":
        resp: web.StreamResponse = web.Response()
    else:
        try:
            resp = await handler(request)
        except web.HTTPException as ex:
            resp = ex
    if (
        DASHBOARD_ENABLED
        and origin
        and (origin == DASHBOARD_BASE_URL or origin in LANDING_ORIGINS)
    ):
        # Origen confiable: eco del origin + credentials para que las cookies de
        # sesión viajen. No va por el comodín "*" de abajo: Allow-Origin "*" y
        # Allow-Credentials son incompatibles.
        resp.headers["Access-Control-Allow-Origin"] = origin
        resp.headers["Access-Control-Allow-Credentials"] = "true"
        # El valor de Allow-Origin depende del Origin del request -- sin Vary,
        # un caché compartido delante (Cloudflare) podría guardar la respuesta
        # armada para un origin confiable y servirla tal cual a otro. No es
        # una fuga (el navegador igual compara Allow-Origin contra SU propio
        # origin y bloquea si no matchea), pero rompe el fetch legítimo del
        # origin que no recibió su propio eco.
        resp.headers["Vary"] = "Origin"
    elif request.method in ("GET", "OPTIONS") and request.path in _PUBLIC_GETS:
        resp.headers["Access-Control-Allow-Origin"] = "*"
    resp.headers["Access-Control-Allow-Methods"] = (
        "GET, POST, PUT, PATCH, DELETE, OPTIONS"
    )
    resp.headers["Access-Control-Allow-Headers"] = "Content-Type"
    return resp


_CSRF_UNSAFE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
# /webhooks/ (Polar) es server-to-server: no viene de un navegador, no lleva
# cookie de sesión y se autentica con su propia firma.
_CSRF_EXEMPT_PREFIXES = ("/webhooks/",)


def _origin_allowed(request: web.Request) -> bool:
    """¿Esta request de escritura viene de una página nuestra?

    Con `Origin` (los navegadores lo mandan en todo POST/PUT/PATCH/DELETE)
    manda ese: tiene que ser el dashboard o un origen de la landing. Un
    `Origin: null` (iframe con sandbox, algunos redirects) tampoco pasa. Sin
    `Origin`, `Sec-Fetch-Site` decide: solo `same-origin` o `none` (el usuario
    escribió la URL). Sin ninguno de los dos no hay navegador de por medio --
    curl, un script propio -- y esa request igual necesita la cookie de sesión
    que solo nuestro login entrega, así que se deja pasar."""
    origin = request.headers.get("Origin")
    if origin is not None:
        return origin.rstrip("/") in ({DASHBOARD_BASE_URL} | set(LANDING_ORIGINS))
    site = request.headers.get("Sec-Fetch-Site")
    return site is None or site in ("same-origin", "none")


@web.middleware
async def _csrf_origin_middleware(request: web.Request, handler) -> web.StreamResponse:
    """Defensa en profundidad contra CSRF en las escrituras de la API.

    Hoy ya se apoya en SameSite=Lax de la cookie y, en los endpoints con cuerpo
    JSON, en que `_json_body` rechaza los Content-Type que un <form> puede
    mandar sin preflight. Quedaban sin esa segunda capa los ~10 endpoints de
    escritura SIN cuerpo JSON (por ejemplo vaciar el corpus o bloquear un GIF):
    solo dependían de SameSite, que no cubre a un sitio del mismo sitio -- la
    cookie lleva Domain=.purgito.app, así que la comparte cualquier
    subdominio -- ni a un navegador que lo ignore. Validar Origin cierra ambos."""
    if request.method in _CSRF_UNSAFE_METHODS and not request.path.startswith(
        _CSRF_EXEMPT_PREFIXES
    ):
        if not _origin_allowed(request):
            log.warning(
                "Request %s %s rechazada: Origin=%r Sec-Fetch-Site=%r",
                request.method,
                request.path,
                request.headers.get("Origin"),
                request.headers.get("Sec-Fetch-Site"),
            )
            return web.json_response({"error": "origen no permitido"}, status=403)
    return await handler(request)


@web.middleware
async def _error_middleware(request: web.Request, handler) -> web.StreamResponse:
    """Red de contención para excepciones no atajadas en un handler.

    Sin esto, aiohttp responde por su cuenta ante cualquier excepción sin
    capturar: 500 con `Content-Type: text/plain` y el body literal "500
    Internal Server Error\\n\\nServer got itself in trouble" (confirmado
    contra un server aiohttp mínimo) -- ni remotamente el JSON que el resto
    de esta API siempre devuelve (`Web: aiohttp puro, solo JSON`, ver
    CLAUDE.md). El dashboard (`apiFetch` en panel.js) espera poder hacerle
    `.json()` a cualquier respuesta de error para leer su campo `error`; con
    un body de texto plano eso tira una excepción de parseo en el navegador,
    así que el usuario ni siquiera llega a ver el "Error 500" pelado que ya
    señalaba el hallazgo #10 de AUDITORIA_UX.md -- ve una pantalla rota sin
    ningún mensaje.

    `web.HTTPException` (404, redirects de /auth/*, 401 propios, etc.) se
    deja pasar tal cual: son respuestas deliberadas de un handler, no bugs.
    Solo lo que llega acá como una excepción cualquiera (un bug real) se
    homogeniza a JSON.

    Colocado DESPUÉS de `_cors_middleware`/`_security_headers_middleware` en
    la lista de `web.Application(middlewares=[...])` -- aiohttp encadena esa
    lista como capas anidadas en orden, así que este queda como la capa más
    interna, la más cercana al handler real. La respuesta 500 que arma sigue
    pasando hacia afuera por los otros dos middlewares, así que llega con
    cabeceras CORS y de seguridad como cualquier otra respuesta, en vez de
    quedar pelada."""
    try:
        return await handler(request)
    except web.HTTPException:
        raise
    except Exception as exc:
        log.exception("Excepción no atajada en %s %s", request.method, request.path)
        obs_hooks.security(
            "system.unhandled_exception",
            method=request.method,
            endpoint=_route_label(request),
            error_type=type(exc).__name__,
        )
        return web.json_response(
            {"error": "ocurrió un error inesperado, intenta de nuevo más tarde"},
            status=500,
        )


# ---------------- Permisos por guild ----------------


def _filter_manage_guilds(guilds: list[dict]) -> list[dict]:
    """Filtra los guilds donde el usuario es owner o tiene MANAGE_GUILD/ADMINISTRATOR."""
    manage = []
    for g in guilds:
        try:
            perms = int(g.get("permissions") or 0)
        except (TypeError, ValueError):
            perms = 0
        if g.get("owner") or perms & (_MANAGE_GUILD | _ADMINISTRATOR):
            manage.append(g)
    return manage


async def _fetch_manage_guilds(
    request: web.Request, force: bool = False
) -> list[dict] | None:
    """Guilds del usuario donde tiene MANAGE_GUILD/owner, cacheados 5 min por user_id.

    ``force`` salta el TTL (botón "Recargar" del perfil) pero NO borra la
    entrada cacheada: si Discord contesta 429 —su límite en este endpoint es de
    ~1 req/s por token— la lista vieja sigue ahí para devolverla. Borrarla haría
    que dos clicks seguidos parecieran una sesión expirada.
    """
    session = await get_session(request)
    user_id = session.get("user_id")
    token = session.get("access_token")
    if not user_id or not token:
        return None
    now = time.monotonic()
    cached = _user_guilds_cache.get(user_id)
    if cached and not force and cached[0] > now:
        return cached[1]
    try:
        http = request.app["http"]
        async with http.get(
            f"{_DISCORD_API}/users/@me/guilds",
            headers={"Authorization": f"Bearer {token}"},
        ) as r:
            if r.status != 200:
                log.warning(
                    "GET /users/@me/guilds devolvió %s para user %s "
                    "(429 = rate limit de Discord en este endpoint)",
                    r.status,
                    user_id,
                )
                if r.status == 429 and cached:
                    # Rate limit transitorio: mejor servir la lista vencida que desloguear.
                    return cached[1]
                return None
            guilds = await r.json()
    except (aiohttp.ClientError, asyncio.TimeoutError):
        log.exception("Fallo consultando /users/@me/guilds")
        return None
    manage = _filter_manage_guilds(guilds)
    _user_guilds_cache[user_id] = (now + _GUILDS_CACHE_TTL, manage)
    return manage


async def _fetch_manager_guilds(
    request: web.Request, manage_ids: set[int]
) -> list[discord.Guild]:
    """Guilds donde el usuario NO tiene MANAGE_GUILD pero sí el rol de
    Gestor que el admin real de ese guild eligió (settings.manager_role_id).

    A diferencia de _fetch_manage_guilds no depende de la lista de guilds de
    la sesión OAuth ni tiene TTL de cache propio: recorre los guilds donde
    el BOT está (un conjunto chico para un bot de este tamaño) y, de esos,
    solo hace fetch_member en los que de verdad tienen un manager_role_id
    configurado -- la mayoría no, así que el costo real es proporcional a
    cuántos guilds delegan Gestor, no al total de guilds del bot.
    """
    session = await get_session(request)
    user_id = session.get("user_id")
    if not user_id:
        return []
    bot = request.app["bot"]
    result = []
    for guild in bot.guilds:
        if guild.id in manage_ids:
            continue
        role_id = await get_manager_role(guild.id)
        if role_id is None:
            continue
        try:
            member = await guild.fetch_member(int(user_id))
        except discord.HTTPException:
            continue
        if any(r.id == role_id for r in member.roles):
            result.append(guild)
    return result


async def _session_logged_in(session) -> bool:
    """True si la sesión tiene un usuario Y su sid no fue revocado por logout.

    EncryptedCookieStorage no tiene session store del lado del server: la
    sesión entera vive cifrada en la cookie, así que sin este chequeo un
    logout solo borra la cookie del navegador que lo pidió -- una copia
    tomada antes (XSS, log, dispositivo compartido) seguiría autenticando
    hasta que la cookie expire sola. `sid` se mintea en el login
    (_auth_callback) y revoke_session lo marca en logout (_auth_logout);
    sesiones viejas sin `sid` (pre-fix) no se pueden revocar individualmente,
    igual que antes.
    """
    if not session.get("user_id"):
        return False
    sid = session.get("sid")
    if sid and await is_session_revoked(sid):
        obs_hooks.security("auth.session_revoked", user_id=session.get("user_id"))
        return False
    return True


def _can_administer(session) -> bool:
    """True si la sesión puede usar los paneles de administración de servidores.

    Autenticar (¿quién eres?) y autorizar la administración (¿gestionas algún
    servidor?) son cosas distintas: cualquier cuenta de Discord inicia sesión para
    usar el Centro de Privacidad (/api/me/privacy*), pero solo quien administraba
    algún servidor al iniciar sesión (`can_manage`, fijado en _auth_callback) llega
    a los paneles, a los datos de Premium y a las rutas de servidor. Las sesiones
    anteriores a este campo ya habían pasado ese filtro, por eso el valor por
    defecto es True."""
    return session.get("can_manage", True) is not False


async def _note_permission_denied(
    request: web.Request, guild_id: int | None, reason: str
) -> None:
    """permission.denied; best-effort (los tests usan requests falsos)."""
    try:
        session = await get_session(request)
        obs_hooks.security(
            "permission.denied",
            guild_id=guild_id,
            user_id=session.get("user_id"),
            endpoint=_route_label(request),
            method=request.method,
            reason=reason,
            source_id=obs_events.source_id(_client_ip(request)),
        )
    except Exception:
        pass


async def check_guild_access(
    request: web.Request, guild_id: int
) -> web.Response | None:
    """None si el usuario puede administrar el guild; si no, la respuesta de error."""
    manage = await _fetch_manage_guilds(request)
    if manage is None:
        return web.json_response(
            {"error": "sesión expirada, inicia sesión de nuevo"}, status=401
        )
    if not any(int(g["id"]) == guild_id for g in manage):
        await _note_permission_denied(request, guild_id, "not_guild_manager")
        return web.json_response({"error": "acceso denegado"}, status=403)
    return None


def guild_api(handler):
    """Handler de API por guild: exige login + manage_guild + que el bot esté
    en ese guild, y pasa guild_id ya validado."""

    async def wrapper(request: web.Request) -> web.StreamResponse:
        session = await get_session(request)
        if not await _session_logged_in(session):
            return web.json_response({"error": "no autenticado"}, status=401)
        if not _can_administer(session):
            await _note_permission_denied(request, None, "not_admin_session")
            return web.json_response({"error": "acceso denegado"}, status=403)
        try:
            guild_id = int(request.match_info["guild_id"])
        except (KeyError, ValueError):
            return web.json_response({"error": "guild_id inválido"}, status=400)
        denied = await check_guild_access(request, guild_id)
        if denied is not None:
            return denied
        if _bot_guild(request, guild_id) is None:
            return web.json_response(
                {"error": "el bot no está en ese servidor"}, status=404
            )
        if getattr(request, "method", "GET") in _GUILD_API_WRITE_METHODS:
            # user_id, no IP: ya hay sesión válida acá, y es más preciso que
            # la IP (varios admins detrás del mismo NAT no comparten cupo,
            # y una IP que rota no lo resetea).
            key = str(session.get("user_id") or _client_ip(request))
            if not _rate_ok(_rate_guild_api_write, key, 60):
                return web.json_response(
                    {"error": "demasiadas solicitudes"}, status=429
                )
        return await handler(request, guild_id)

    return wrapper


def _set_gestor_access(request: web.Request, value: bool) -> None:
    """request[...] es la MutableMapping que aiohttp expone para colgar
    estado propio en la request real -- pero los FakeRequest a mano que usan
    los tests (docenas de archivos, ninguno pensado para esto) son objetos
    planos sin esa interfaz. El fallback a setattr los deja seguir sirviendo
    sin tocar cada uno."""
    try:
        request["is_gestor_access"] = value
    except TypeError:
        request.is_gestor_access = value


def _get_gestor_access(request: web.Request) -> bool:
    try:
        return bool(request["is_gestor_access"])
    except (TypeError, KeyError):
        return bool(getattr(request, "is_gestor_access", False))


async def check_guild_manager_access(
    request: web.Request, guild_id: int
) -> web.Response | None:
    """None si el usuario puede administrar el guild (check_guild_access) O
    es Gestor ahí: tiene, en ese guild puntual, el rol de Discord que el
    admin real eligió como manager_role_id (ver settings.manager_role_id).

    Gestor es un nivel reducido, no una MANAGE_GUILD alternativa: no mira
    los permisos de Discord de la sesión en absoluto, solo si el usuario
    tiene ese rol puntual como miembro real del guild ahora mismo (fetch_member,
    no la sesión ni ningún cache de OAuth) -- mismo criterio de
    "el permiso amplio no implica el alcance puntual" que ya documenta
    _member_can_view_channel más abajo, aplicado a la inversa: acá el
    alcance puntual (un rol) tampoco puede inferirse de nada cacheado.
    """
    denied = await check_guild_access(request, guild_id)
    if denied is None:
        # Ya es admin real (MANAGE_GUILD/owner): ve el guild entero, no solo
        # lo que él mismo puede ver en Discord (ver is_gestor_access, más
        # abajo, para el caso contrario).
        _set_gestor_access(request, False)
        return None

    session = await get_session(request)
    if not await _session_logged_in(session):
        return web.json_response({"error": "no autenticado"}, status=401)
    if not _can_administer(session):
        return denied

    bot_guild = _bot_guild(request, guild_id)
    if bot_guild is None:
        return web.json_response(
            {"error": "el bot no está en ese servidor"}, status=404
        )

    role_id = await get_manager_role(guild_id)
    if role_id is None:
        return denied

    try:
        member = await bot_guild.fetch_member(int(session["user_id"]))
    except discord.HTTPException:
        return denied

    if any(r.id == role_id for r in member.roles):
        # A diferencia de MANAGE_GUILD, el rol de Gestor no implica que el
        # usuario pueda ver todos los canales del guild en Discord (puede
        # haber canales privados de staff que ni el bot le muestra a él).
        # is_gestor_access le dice a los endpoints que listan/usan canales
        # (_api_channels, _resolve_target_channel) que filtren por lo que
        # ESTE miembro puntual puede ver, no por lo que ve el bot -- mismo
        # criterio que _member_can_view_channel ya aplica para corpus, pero
        # acá scoped a Gestor en vez de a todo guild_api (un admin real SÍ
        # necesita ver canales que él personalmente tiene ocultos, para
        # poder auditarlos).
        _set_gestor_access(request, True)
        return None
    return denied


def guild_api_manager(handler):
    """Como guild_api, pero además acepta al Gestor del guild (ver
    check_guild_manager_access). Usar SOLO en los endpoints que de verdad
    corresponden a las áreas que el admin real le puede delegar a un Gestor
    (Anuncios, Embeds, Frases, Triggers, Reacciones, GIFs, YouTube/Twitch/
    RSS, más /channels y /roles como utilidades de solo lectura que esas
    áreas necesitan) -- todo lo demás (Premium, Canales, Prefijo, Limpieza,
    Chat, Estilo, Historial, Estadísticas, Eventos) sigue con @guild_api a
    secas, admin-only, sin excepción.

    Cuerpo casi idéntico a guild_api a propósito: se prefirió duplicar estas
    ~15 líneas antes que agregarle un parámetro a guild_api y arriesgar los
    ~90 endpoints que ya lo usan sin querer tocarlos. La única diferencia
    real es check_guild_manager_access en vez de check_guild_access.
    """

    async def wrapper(request: web.Request) -> web.StreamResponse:
        session = await get_session(request)
        if not await _session_logged_in(session):
            return web.json_response({"error": "no autenticado"}, status=401)
        if not _can_administer(session):
            await _note_permission_denied(request, None, "not_admin_session")
            return web.json_response({"error": "acceso denegado"}, status=403)
        try:
            guild_id = int(request.match_info["guild_id"])
        except (KeyError, ValueError):
            return web.json_response({"error": "guild_id inválido"}, status=400)
        denied = await check_guild_manager_access(request, guild_id)
        if denied is not None:
            return denied
        if _bot_guild(request, guild_id) is None:
            return web.json_response(
                {"error": "el bot no está en ese servidor"}, status=404
            )
        if getattr(request, "method", "GET") in _GUILD_API_WRITE_METHODS:
            key = str(session.get("user_id") or _client_ip(request))
            if not _rate_ok(_rate_guild_api_write, key, 60):
                return web.json_response(
                    {"error": "demasiadas solicitudes"}, status=429
                )
        return await handler(request, guild_id)

    return wrapper


# Los únicos tres Content-Type que el Fetch/CORS spec deja mandar SIN
# preflight ("simple request") -- son justo los tres únicos que un <form>
# nativo de HTML puede emitir; ninguna otra API de navegador los produce sola.
# Nuestro propio panel (apiFetch, landing/js/core/api.js) siempre manda
# application/json, así que un body con uno de estos tres solo puede venir de
# un <form> ajeno o de un fetch armado a mano para esquivar el preflight de
# CORS -- y json.loads no mira el Content-Type, así que igual podía parsear
# como JSON válido (el truco clásico de "JSON polyglot" en un form
# enctype=text/plain con un único input). De ahí en más la única defensa
# quedaba en SameSite=Lax de la cookie de sesión, que no cubre TODOS los
# clientes (navegadores que ignoran el atributo, o la ventana de gracia que
# algunos dan a una cookie Lax recién seteada en un POST de navegación
# top-level). Rechazar acá hace que cualquier llamada cross-origin dependa
# del preflight -- que ya bloquea el origin no permitido -- sin depender de
# esa ventana de tiempo ni de qué tan bien un navegador puntual implemente
# SameSite.
_CORS_SAFELISTED_CONTENT_TYPES = (
    "application/x-www-form-urlencoded",
    "multipart/form-data",
    "text/plain",
)


def _is_simple_request_content_type(request: web.Request) -> bool:
    headers = getattr(request, "headers", None) or {}
    ctype = headers.get("Content-Type", "").split(";")[0].strip().lower()
    return ctype in _CORS_SAFELISTED_CONTENT_TYPES


async def _json_body(request: web.Request) -> dict | None:
    if _is_simple_request_content_type(request):
        return None
    try:
        data = await request.json()
    except Exception:
        return None
    return data if isinstance(data, dict) else None


def _to_int(value) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _with_str_channel_id(row: dict | None) -> dict | None:
    """channel_id sale de SQLite como int de Python; json_response lo serializa
    como número JSON. Los snowflakes de Discord superan 2^53, así que JS lo
    redondea al parsear (Number pierde precisión) y el front termina
    comparando un ID que no es el real — se ve como "canal no disponible" en
    selects que sí tienen ese canal (eventos del servidor, anuncios
    programados). El resto de los endpoints ya devuelven channel_id como str
    por esto mismo; acá se aplica igual sin duplicar el resto del dict."""
    if row is None:
        return None
    if row.get("channel_id") is not None:
        row = {**row, "channel_id": str(row["channel_id"])}
    return row


def _bot_guild(request: web.Request, guild_id: int):
    return request.app["bot"].get_guild(guild_id)


async def _member_can_view_channel(request: web.Request, guild, channel) -> bool:
    """True si el USUARIO de la sesión (no el bot) puede ver `channel` en
    Discord real.

    guild_api solo exige MANAGE_GUILD en algún lado del servidor -- ese
    permiso NO incluye ver canales con overwrites que se los esconden
    (Discord los trata separados). Sin este chequeo, alguien con MANAGE_GUILD
    pero sin acceso a un canal privado podía anotarlo en
    corpus_allowed_channels: el bot sí lo ve y aprende de ahí, y esa lectura
    termina mezclada en el Markov que CUALQUIERA ve después en un canal
    público -- el corpus se genera por guild entero, no por canal (ver
    generation.build_markov_model). Mismo patrón de la Sección 9 (R1): un
    permiso amplio (MANAGE_GUILD, ahí MANAGE_GUILD-sin-roles) no implica el
    alcance puntual que la acción necesita.

    fetch_member (no get_member): el bot corre con Intents.default(), sin el
    intent privilegiado de members, así que su cache de miembros no es
    confiable para alguien que solo usa el panel web y nunca interactúa por
    Discord -- sin un fetch en vivo, el chequeo le fallaría igual a un admin
    legítimo que a un atacante. Ante cualquier error (ya no es miembro,
    Discord caído) se niega: mismo criterio restrictivo que
    _reject_unassignable_roles.
    """
    session = await get_session(request)
    try:
        member = await guild.fetch_member(int(session["user_id"]))
    except discord.HTTPException:
        return False
    return channel.permissions_for(member).view_channel


async def _gestor_channel_visibility(request: web.Request, guild):
    """None si la request no es de un Gestor (ver is_gestor_access en
    check_guild_manager_access) -- un admin real no se filtra, ve el guild
    completo igual que antes. Si SÍ es de un Gestor, filtra a este miembro
    puntual: a diferencia de MANAGE_GUILD, tener el rol de Gestor no implica
    que Discord le muestre a este usuario todos los canales del servidor
    (puede haber canales de staff que ni el bot le expone) -- mismo criterio
    que _member_can_view_channel, pero un solo fetch_member acá en vez de
    uno por canal (_api_channels puede listar decenas)."""
    if not _get_gestor_access(request):
        return None
    session = await get_session(request)
    try:
        member = await guild.fetch_member(int(session["user_id"]))
    except discord.HTTPException:
        return lambda channel: False
    return lambda channel: bool(
        getattr(channel, "permissions_for", None)
        and channel.permissions_for(member).view_channel
    )


async def _reject_gestor_hidden_channel(
    request: web.Request, guild, channel_id: int | None
) -> web.Response | None:
    """None si `channel_id` es válido como destino; si no, la respuesta de
    error. Mismo criterio que _api_channels/_resolve_target_channel (ver
    _gestor_channel_visibility) pero para los endpoints que reciben un
    channel_id directo en el body en vez de resolverlo con esa función
    compartida: frase_channels, frase_pack_channels, triggers, YouTube,
    Twitch y RSS también dejan elegir a qué canal postea el bot, y sin esto
    un Gestor podía apuntar cualquiera de esos a un canal que él mismo no
    ve en Discord con solo conocer/adivinar el ID -- la UI no se lo iba a
    ofrecer (el picker ya sale filtrado por _api_channels), pero nada
    impedía mandar el request a mano."""
    if channel_id is None:
        return None
    visible = await _gestor_channel_visibility(request, guild)
    if visible is None:
        return None
    channel = guild.get_channel(channel_id) if guild else None
    if channel is None or not visible(channel):
        return web.json_response(
            {"error": "ese canal no existe en este servidor"}, status=400
        )
    return None


# Acciones del dashboard que además se emiten como evento de seguridad: las
# que cambian quién puede administrar, borran datos o mandan mensajes en
# nombre del bot. El resto queda solo en audit_log.
_SENSITIVE_AUDIT_ACTIONS = frozenset(
    {
        "corpus.amnesia",
        "manager_role.set",
        "manager_role.clear",
        "prefix.set",
        "prefix.reset",
        "exempt_roles.add",
        "exempt_roles.remove",
        "excluded_users.add",
        "excluded_users.remove",
        "updates_channel.set",
        "embeds.send",
        "embeds.schedule",
    }
)


async def _log_audit(
    request: web.Request,
    guild_id: int,
    action: str,
    detail: str | None = None,
    previous_detail: str | None = None,
) -> None:
    """Registra quién hizo un cambio de config desde el dashboard. Se llama al
    final de cada handler de mutación bajo @guild_api, después de que la
    escritura ya se confirmó -- guild_api garantiza que la sesión existe.

    previous_detail es opcional y solo tiene sentido para un ajuste de un
    único valor (el caller lo arma leyendo el estado ANTES de mutar) -- la
    mayoría de las acciones (altas/bajas de listas) no lo pasan."""
    session = await get_session(request)
    await log_audit(
        guild_id,
        int(session["user_id"]),
        str(session.get("username") or "panel"),
        action,
        detail,
        previous_detail,
    )
    if action in _SENSITIVE_AUDIT_ACTIONS:
        # Solo la acción: el detalle puede traer texto del usuario.
        obs_hooks.security(
            "security.admin_action",
            guild_id=guild_id,
            user_id=session["user_id"],
            action=action,
        )


async def _api_health(request: web.Request) -> web.Response:
    # "ok" se conserva por compatibilidad con consumidores existentes;
    # "status" es el formato que espera el monitor externo.
    return web.json_response(
        {"ok": True, "status": "ok"}, headers={"Cache-Control": "no-store"}
    )


# ---------------- Observabilidad: readiness, details, metrics, alertas ----------------
# /health (liveness) NO cambia. Lo de abajo es nuevo y nginx NO lo publica
# (solo `location = /health`): se consulta directo en 127.0.0.1 -- collector
# local, SSH o Tailscale. /health/ready es sin token y devuelve lo mínimo;
# el resto exige OBSERVABILITY_TOKEN (sin token configurado = 404).


async def _db_ping() -> None:
    db = await get_db()
    async with db.execute("SELECT 1") as cur:
        await cur.fetchone()


async def _api_health_ready(request: web.Request) -> web.Response:
    result = await obs_runtime.readiness(request.app["bot"], _db_ping)
    return web.json_response(
        {"ready": result["ready"]}, status=200 if result["ready"] else 503
    )


def _internal_gate(request: web.Request) -> web.Response | None:
    verdict = obs_runtime.internal_access(request.headers, OBSERVABILITY_TOKEN)
    if verdict in ("disabled", "proxied"):
        return web.json_response({"error": "no encontrado"}, status=404)
    if verdict == "denied":
        obs_hooks.security(
            "permission.denied",
            endpoint=_route_label(request),
            reason="observability_token_invalid",
            source_id=obs_events.source_id(_client_ip(request)),
        )
        return web.json_response({"error": "no autorizado"}, status=401)
    return None


async def _api_health_details(request: web.Request) -> web.Response:
    if (blocked := _internal_gate(request)) is not None:
        return blocked
    bot = request.app["bot"]
    ready = await obs_runtime.readiness(bot, _db_ping)
    return web.json_response(obs_runtime.details(bot, ready))


async def _api_metrics(request: web.Request) -> web.Response:
    if (blocked := _internal_gate(request)) is not None:
        return blocked
    from observability import service_state

    engine = obs_rules.get()
    # `purgito_ready` solo se actualizaba al consultar /health/ready o /health/details:
    # sin nadie sondeando eso, /metrics mostraba 0 (el valor inicial) con el bot sano.
    # readiness() está cacheada 5 s y hace un SELECT 1 con timeout de 2 s.
    ready = await obs_runtime.readiness(request.app["bot"], _db_ping)
    obs_metrics.refresh_gauges(
        bot=request.app["bot"],
        state=service_state.get(),
        alerts_open=engine.store.open_count() if engine else 0,
        ready=ready["ready"],
    )
    body, content_type = obs_metrics.render()
    return web.Response(body=body, headers={"Content-Type": content_type})


async def _api_internal_alerts(request: web.Request) -> web.Response:
    if (blocked := _internal_gate(request)) is not None:
        return blocked
    status = request.query.get("status")
    if status is not None and status not in obs_rules.STATUSES:
        return web.json_response({"error": "status inválido"}, status=400)
    engine = obs_rules.get()
    alerts = engine.store.list(status) if engine else []
    return web.json_response({"alerts": alerts})


# ---------------- API: estado público (/es/estado, sin login) ----------------

_PROCESS_START = time.monotonic()


def _process_memory_mb() -> float | None:
    """RSS actual del proceso en MB, leído de /proc/self (Linux, que es lo
    que corre en el droplet) -- no vale la pena sumar psutil como dependencia
    solo para esto. None si no está disponible (dev en otro SO); el frontend
    lo muestra como "—"."""
    try:
        with open("/proc/self/status") as f:
            for line in f:
                if line.startswith("VmRSS:"):
                    return round(int(line.split()[1]) / 1024, 1)
    except Exception:
        pass
    return None


async def _api_status(request: web.Request) -> web.Response:
    """Estado general del proceso para /es/estado: pública, sin sesión.
    bot.latency es NaN/inf antes del primer heartbeat -- se manda None en
    vez de un número sin sentido."""
    bot = request.app["bot"]
    latency_ms = round(bot.latency * 1000) if math.isfinite(bot.latency) else None
    return web.json_response(
        {
            "uptime_seconds": int(time.monotonic() - _PROCESS_START),
            "memory_mb": _process_memory_mb(),
            "latency_ms": latency_ms,
            "guild_count": len(bot.guilds),
            "member_count": sum(g.member_count or 0 for g in bot.guilds),
        }
    )


async def _api_status_guild(request: web.Request) -> web.Response:
    """Info pública de un guild puntual (buscador de /es/estado): sin login,
    así que nada de configuración ni datos sensibles -- solo lo que ya se ve
    mirando el servidor desde afuera."""
    ip = _client_ip(request)
    if not _rate_ok(_rate_status_search, ip, 20):
        return web.json_response({"error": "rate limit"}, status=429)
    guild_id = _to_int(request.match_info.get("guild_id"))
    if guild_id is None:
        return web.json_response({"error": "guild_id inválido"}, status=400)
    guild = request.app["bot"].get_guild(guild_id)
    if guild is None:
        return web.json_response({"found": False})
    return web.json_response(
        {
            "found": True,
            "name": guild.name,
            "icon_url": guild.icon.with_size(128).url if guild.icon else None,
            "member_count": guild.member_count,
            "premium": is_premium_guild(guild.id),
        }
    )


_rate_bucket_names: dict[int, str] = {}
# (bucket, clave) -> último evento emitido: un cliente bloqueado reintentando
# en loop no debe generar un evento por request.
_rate_event_last: LRUDict = LRUDict(512)
_RATE_EVENT_MIN_INTERVAL = 10.0


def _note_rate_limited(store: LRUDict, key: str) -> None:
    """Emite rate_limit.triggered (con throttle). Nunca propaga."""
    try:
        if not _rate_bucket_names:
            for name, value in globals().items():
                if name.startswith("_rate_") and isinstance(value, LRUDict):
                    _rate_bucket_names[id(value)] = name[len("_rate_") :]
        bucket = _rate_bucket_names.get(id(store), "unknown")
        now = time.monotonic()
        last = _rate_event_last.get((bucket, key))
        if last is not None and now - last < _RATE_EVENT_MIN_INTERVAL:
            return
        _rate_event_last[(bucket, key)] = now
        obs_hooks.security(
            "rate_limit.triggered",
            bucket=bucket,
            source_id=obs_events.source_id(str(key)),
        )
    except Exception:
        pass


def _rate_ok(store: LRUDict, ip: str, limit: int, window: float = 60.0) -> bool:
    now = time.monotonic()
    ts = [t for t in store.get(ip, []) if now - t < window]
    if len(ts) >= limit:
        store[ip] = ts
        _note_rate_limited(store, ip)
        return False
    ts.append(now)
    store[ip] = ts
    return True


def _valid_gif_url(url: str) -> bool:
    # Se valida el host real, no un substring: "https://evil.com/tenor.com" no pasa.
    try:
        host = (urlparse(url).hostname or "").lower()
    except ValueError:
        return False
    if url.startswith(("http://", "https://")) and (
        host in ("tenor.com", "giphy.com")
        or host.endswith((".tenor.com", ".giphy.com"))
    ):
        return True
    # gif_key_from_url exige el prefijo con "/" final: sin eso,
    # "https://pub.dominio.evil.com/x" pasaría el startswith de
    # "https://pub.dominio".
    return r2.gif_key_from_url(url) is not None


def _channel_name(guild, channel_id: int | None) -> str | None:
    if guild is None or channel_id is None:
        return None
    return getattr(guild.get_channel(channel_id), "name", None)


def _member_brief(request: web.Request, guild, user_id: int) -> dict:
    """Nombre + avatar para mostrar un user_id en el panel (remitentes de
    GIFs). Mismo fallback member -> user en caché que ya usan
    _api_excluded_users_get/_api_members_search, sin fetch_member remoto: acá
    se llama en lote (uno por remitente distinto), no para un usuario puntual."""
    member = guild.get_member(user_id) if guild else None
    if member:
        return {
            "user_id": str(user_id),
            "user_name": member.display_name,
            "avatar_url": str(member.display_avatar.url)
            if member.display_avatar
            else None,
        }
    user_obj = request.app["bot"].get_user(user_id)
    if user_obj:
        return {
            "user_id": str(user_id),
            "user_name": user_obj.display_name,
            "avatar_url": str(user_obj.display_avatar.url)
            if user_obj.display_avatar
            else None,
        }
    return {
        "user_id": str(user_id),
        "user_name": f"Usuario ({user_id})",
        "avatar_url": None,
    }


def _gif_message_url(
    guild_id: int, channel_id: int | None, message_id: int | None
) -> str | None:
    """Link directo al mensaje de origen de un GIF -- None cuando se agregó a
    mano (/gif_add o el input del panel) y no hay mensaje real al que ir."""
    if not channel_id or not message_id:
        return None
    return f"https://discord.com/channels/{guild_id}/{channel_id}/{message_id}"


# ---------------- GIF API ----------------


async def _gif_add_impl(request: web.Request, guild_id: int) -> web.Response:
    ip = _client_ip(request)
    if not _rate_ok(_rate_post, ip, 5):
        return web.json_response({"error": "rate limit"}, status=429)
    data = await _json_body(request)
    url = (data.get("url") or "").strip() if data else ""
    if not url or not _valid_gif_url(url):
        return web.json_response({"error": "url inválida o no permitida"}, status=400)
    session = await get_session(request)
    inserted, evicted_id = await save_gif_url(
        guild_id, url, user_id=int(session["user_id"])
    )
    total = await count_gif_urls(guild_id)
    resp = {"inserted": inserted, "total": total}
    if inserted:
        await _log_audit(request, guild_id, "gifs.add", detail=url)
        gif = await get_gif_by_url(guild_id, url)
        if gif:
            resp["gif"] = gif
        if evicted_id is not None:
            resp["evicted_id"] = evicted_id
    return web.json_response(resp)


async def _gif_delete_impl(
    request: web.Request, guild_id: int, raw_id: str
) -> web.Response:
    ip = _client_ip(request)
    if not _rate_ok(_rate_delete, ip, 3):
        return web.json_response({"error": "rate limit"}, status=429)
    gif_id = _to_int(raw_id)
    if gif_id is None:
        return web.json_response({"error": "id inválido"}, status=400)
    deleted = await delete_gif_url_by_id(guild_id, gif_id)
    if deleted:
        await _log_audit(request, guild_id, "gifs.remove", detail=f"gif_id={gif_id}")
    return web.json_response({"deleted": deleted})


async def _gif_block_impl(
    request: web.Request, guild_id: int, raw_id: str
) -> web.Response:
    ip = _client_ip(request)
    if not _rate_ok(_rate_delete, ip, 3):
        return web.json_response({"error": "rate limit"}, status=429)
    gif_id = _to_int(raw_id)
    if gif_id is None:
        return web.json_response({"error": "id inválido"}, status=400)
    gif = await get_gif_by_id(guild_id, gif_id)
    if gif is None:
        return web.json_response({"error": "no encontrado"}, status=404)
    await block_gif(guild_id, gif["content_hash"], gif["url"])
    await _log_audit(request, guild_id, "gifs.block", detail=gif["url"])
    return web.json_response({"blocked": True})


async def _api_me_guilds(request: web.Request) -> web.Response:
    """Servidores que el usuario administra, partidos en los que ya tienen el
    bot (``configured``) y los que no (``available``).

    ``?refresh=1`` lo manda el botón "Recargar" de /es/perfil: vuelve a
    preguntarle la lista a Discord en vez de servir el cache de 5 min, que es
    justo lo que hace falta después de invitar el bot a un servidor nuevo.
    """
    session = await get_session(request)
    if not await _session_logged_in(session):
        return web.json_response({"error": "no autenticado"}, status=401)
    if not _can_administer(session):
        # Cuenta sin servidores que administrar: no es un error, solo no hay nada.
        return web.json_response({"configured": [], "available": []})
    manage = await _fetch_manage_guilds(
        request, force=request.query.get("refresh") == "1"
    )
    if manage is None:
        return web.json_response(
            {"error": "sesión expirada, inicia sesión de nuevo"}, status=401
        )
    bot = request.app["bot"]
    bot_guild_ids = {g.id for g in bot.guilds}
    configured, available = [], []
    for g in manage:
        gid = int(g["id"])
        oauth_icon = g.get("icon")
        oauth_icon_url = (
            f"https://cdn.discordapp.com/icons/{gid}/{oauth_icon}.png?size=128"
            if oauth_icon
            else None
        )
        oauth_name = g.get("name", "")
        if gid in bot_guild_ids:
            bot_guild = bot.get_guild(gid)
            name = (
                getattr(bot_guild, "name", None)
                if bot_guild and getattr(bot_guild, "name", None)
                else oauth_name
            ) or ""
            bot_icon = getattr(bot_guild, "icon", None) if bot_guild else None
            if bot_icon is not None:
                try:
                    icon_url = bot_icon.with_size(128).url
                except Exception:
                    icon_url = (
                        str(getattr(bot_icon, "url", None) or oauth_icon_url or "")
                        or None
                    )
            else:
                icon_url = oauth_icon_url
            configured.append(
                {
                    "id": str(gid),
                    "name": name,
                    "icon_url": icon_url,
                    "member_count": getattr(bot_guild, "member_count", None),
                    # Solo estado del servidor -- ver /api/me/billing para
                    # los datos de facturación (plan, período, etc.), que
                    # son privados de quien compró, no de todo admin del guild.
                    "is_premium": is_premium_guild(gid),
                    # is_permanent SÍ es seguro acá (a diferencia de plan/
                    # fechas): es una categoría del servidor, no un dato de
                    # facturación de nadie -- permite que /perfil/facturacion
                    # distinga "premium otorgado por Purgito" de "premium por
                    # una suscripción de OTRO usuario" sin exponer de quién es.
                    "is_permanent": gid in PERMANENT_PREMIUM_GUILD_IDS,
                    "access": "admin",
                }
            )
        else:
            available.append(
                {
                    "id": str(gid),
                    "name": oauth_name,
                    "icon_url": oauth_icon_url,
                    "invite_url": get_invite_url(str(gid)),
                }
            )

    # Guilds donde el usuario no tiene MANAGE_GUILD pero sí el rol de Gestor
    # que el admin real eligió -- solo pueden caer en "configured" (el bot ya
    # está ahí, ver _fetch_manager_guilds), nunca en "available".
    manage_ids = {int(g["id"]) for g in manage}
    for guild in await _fetch_manager_guilds(request, manage_ids):
        icon_url = None
        if guild.icon is not None:
            try:
                icon_url = guild.icon.with_size(128).url
            except Exception:
                icon_url = str(getattr(guild.icon, "url", None) or "") or None
        configured.append(
            {
                "id": str(guild.id),
                "name": guild.name or "",
                "icon_url": icon_url,
                "member_count": guild.member_count,
                "is_premium": is_premium_guild(guild.id),
                "is_permanent": guild.id in PERMANENT_PREMIUM_GUILD_IDS,
                "access": "manager",
            }
        )

    # no-store por el mismo motivo que /api/me: la respuesta es por usuario y
    # delante hay Cloudflare. Sin esto el "Recargar" podría comerse una copia
    # cacheada y no cambiar nada.
    return web.json_response(
        {"configured": configured, "available": available},
        headers={"Cache-Control": "no-store"},
    )


# ---------------- API: canales y roles ----------------


async def is_channel_eligible_for_chat_simulation(
    guild_id: int,
    channel: Any,
    guild: Any,
    *,
    ignored_channels_set: set[int] | None = None,
) -> tuple[bool, str | None]:
    """Determina de forma centralizada si un canal es completamente elegible y
    utilizable por Purgito para el simulador de chat.

    Comprueba:
    1. Existencia del canal.
    2. Permisos efectivos reales de Discord para el bot en ese canal concreto
       (view_channel, send_messages, read_message_history, send_messages_in_threads),
       respetando roles, categorías y overwrites (allow/deny).
    3. Que el canal no esté ignorado/silenciado en la configuración interna de Purgito.
    """
    if channel is None:
        return False, "el canal no existe en este servidor"

    # Permisos efectivos de Discord para el bot en este canal concreto
    bot_member = getattr(guild, "me", None)
    if hasattr(channel, "permissions_for"):
        if bot_member is None:
            return False, "no se pudo verificar los permisos del bot en el servidor"
        perms = channel.permissions_for(bot_member)
        if not getattr(perms, "view_channel", False):
            return False, "Purgito no tiene permiso para ver este canal en Discord"
        if not getattr(perms, "send_messages", False):
            return (
                False,
                "Purgito no tiene permiso para enviar mensajes en este canal en Discord",
            )
        if not getattr(perms, "read_message_history", False):
            return (
                False,
                "Purgito no tiene permiso para leer el historial de mensajes en este canal en Discord",
            )
        if getattr(channel, "parent", None) is not None:
            if not getattr(perms, "send_messages_in_threads", True):
                return (
                    False,
                    "Purgito no tiene permiso para enviar mensajes en este hilo en Discord",
                )
            if getattr(channel, "locked", False):
                return (
                    False,
                    "el hilo está bloqueado en Discord",
                )
    elif bot_member is not None:
        return False, "el tipo de canal no es compatible con envío de mensajes"

    # Configuración interna: canal ignorado / silenciado en Purgito
    channel_id_val = getattr(channel, "id", None)
    if channel_id_val is not None:
        cid = _to_int(channel_id_val)
        if cid is not None:
            if ignored_channels_set is not None:
                is_ignored = cid in ignored_channels_set
            else:
                try:
                    is_ignored = await is_channel_ignored(guild_id, cid)
                except Exception:
                    is_ignored = False
            if is_ignored:
                return (
                    False,
                    "el canal está silenciado (ignorado) en la configuración de Purgito",
                )

    return True, None


@guild_api_manager
async def _api_channels(request: web.Request, guild_id: int) -> web.Response:
    # guild_api_manager ya garantiza que el bot está en el guild.
    guild = _bot_guild(request, guild_id)
    channels = []
    raw_channels = list(guild.text_channels)
    # Un Gestor (a diferencia de un admin real) no necesariamente ve todo el
    # servidor en Discord -- sin este filtro, listaba acá canales privados de
    # staff que ni siquiera puede abrir, y con el ID podía después mandarles
    # un embed/anuncio a través de este mismo panel (ver _resolve_target_channel).
    visible = await _gestor_channel_visibility(request, guild)
    if visible is not None:
        raw_channels = [c for c in raw_channels if visible(c)]
    try:
        raw_channels.sort(
            key=lambda c: (
                getattr(c.category, "position", -1)
                if getattr(c, "category", None)
                else -1,
                getattr(c, "position", 0),
            )
        )
    except Exception:
        pass

    ignored_set = set(await list_ignored_channels(guild_id))
    bot_member = getattr(guild, "me", None)

    for c in raw_channels:
        perms = (
            c.permissions_for(bot_member)
            if hasattr(c, "permissions_for") and bot_member is not None
            else None
        )
        can_view = bool(getattr(perms, "view_channel", False)) if perms else False
        can_send = (
            bool(
                getattr(perms, "view_channel", False)
                and getattr(perms, "send_messages", False)
            )
            if perms
            else False
        )
        can_read_history = (
            bool(getattr(perms, "read_message_history", False)) if perms else False
        )
        is_ignored = int(c.id) in ignored_set
        can_use_simulator, _ = await is_channel_eligible_for_chat_simulation(
            guild_id, c, guild, ignored_channels_set=ignored_set
        )
        category_name = c.category.name if getattr(c, "category", None) else None
        channels.append(
            {
                "id": str(c.id),
                "name": c.name,
                "category": category_name,
                "position": getattr(c, "position", 0),
                "can_view": can_view,
                "can_send": can_send,
                "can_read_history": can_read_history,
                "can_use_simulator": can_use_simulator,
                "is_ignored": is_ignored,
                "can_manage_webhooks": (
                    bool(getattr(perms, "manage_webhooks", False)) if perms else False
                ),
            }
        )

    if request.query.get("for") == "simulator":
        channels = [c for c in channels if c["can_use_simulator"]]

    return web.json_response({"channels": channels})


@guild_api_manager
async def _api_roles(request: web.Request, guild_id: int) -> web.Response:
    guild = _bot_guild(request, guild_id)
    roles = [
        {"id": str(r.id), "name": r.name, "color": f"#{r.colour.value:06x}"}
        for r in guild.roles
        if not r.is_default()
    ]
    return web.json_response({"roles": roles})


# ---------------- API: chat ----------------


@guild_api
async def _api_chat_get(request: web.Request, guild_id: int) -> web.Response:
    """Toggle del chat + los ajustes numéricos de conducta (tab CHAT).

    `channel_id` sigue saliendo por compatibilidad pero está deprecado: los
    canales donde responde a menciones son la lista `mention-channels`
    (`spontaneous-channels` para la participación espontánea).
    """
    settings = await get_chat_settings(guild_id)
    channel_id = settings["channel_id"]
    return web.json_response(
        {
            "enabled": settings["enabled"],
            "channel_id": str(channel_id) if channel_id else None,
            **{k: settings[k] for k in CHAT_TUNABLES},
            # El dashboard necesita los rangos para armar los inputs sin
            # duplicar los límites en el JS.
            "limits": {k: list(v) for k, v in CHAT_TUNABLES.items()},
        }
    )


@guild_api
async def _api_chat_tunables_put(request: web.Request, guild_id: int) -> web.Response:
    """Guarda uno o varios ajustes numéricos del chat (autoguardado por campo).

    Incluye `mention_rate_limit`, que existía en la DB y en la lógica del bot
    desde antes pero nunca había tenido endpoint.
    """
    data = await _json_body(request)
    if data is None:
        return web.json_response({"error": "body inválido"}, status=400)
    unknown = set(data) - set(CHAT_TUNABLES)
    if unknown:
        return web.json_response(
            {"error": f"campos desconocidos: {', '.join(sorted(unknown))}"}, status=400
        )
    previous_settings = await get_chat_settings(guild_id)
    saved = await set_chat_tunables(guild_id, data)
    if not saved:
        return web.json_response(
            {"error": "ningún valor válido para guardar"}, status=400
        )
    previous_values = {k: previous_settings.get(k) for k in saved}
    await _log_audit(
        request,
        guild_id,
        "chat.tunables_update",
        detail=json.dumps(saved),
        previous_detail=json.dumps(previous_values),
    )
    # Devuelve lo guardado ya recortado al rango: si el usuario mandó 5000
    # mensajes, el input se corrige solo en vez de mentir.
    return web.json_response({"ok": True, "saved": saved})


@guild_api
async def _api_channel_settings_get(
    request: web.Request, guild_id: int
) -> web.Response:
    """Tunables de chat de un canal puntual: el efectivo (resuelto, lo que
    de verdad usa cogs/chat.py) y los overrides crudos, para que el
    dashboard pueda marcar campo por campo "default del servidor" vs
    "override acá" sin ambigüedad."""
    channel_id = _to_int(request.match_info.get("channel_id"))
    if channel_id is None:
        return web.json_response({"error": "channel_id inválido"}, status=400)
    effective = await get_effective_chat_settings(guild_id, channel_id)
    overrides = await get_channel_tunables(guild_id, channel_id)
    return web.json_response(
        {
            "effective": {k: effective[k] for k in CHAT_TUNABLES},
            "overrides": overrides,
            "limits": {k: list(v) for k, v in CHAT_TUNABLES.items()},
        }
    )


@guild_api
async def _api_channel_settings_put(
    request: web.Request, guild_id: int
) -> web.Response:
    """Guarda o borra overrides de un canal. Mismo contrato que
    set_channel_tunables: clave ausente en el body no se toca, `null` borra
    el override (vuelve a heredar el default del servidor), un valor lo
    recorta a su rango y lo guarda como override."""
    channel_id = _to_int(request.match_info.get("channel_id"))
    if channel_id is None:
        return web.json_response({"error": "channel_id inválido"}, status=400)
    data = await _json_body(request)
    if data is None:
        return web.json_response({"error": "body inválido"}, status=400)
    unknown = set(data) - set(CHAT_TUNABLES)
    if unknown:
        return web.json_response(
            {"error": f"campos desconocidos: {', '.join(sorted(unknown))}"}, status=400
        )
    previous_overrides = await get_channel_tunables(guild_id, channel_id)
    saved = await set_channel_tunables(guild_id, channel_id, data)
    if not saved:
        return web.json_response(
            {"error": "ningún valor válido para guardar"}, status=400
        )
    previous_values = {k: previous_overrides.get(k) for k in saved}
    await _log_audit(
        request,
        guild_id,
        "channel_settings.update",
        detail=f"channel_id={channel_id} {json.dumps(saved)}",
        previous_detail=f"channel_id={channel_id} {json.dumps(previous_values)}",
    )
    return web.json_response({"ok": True, "saved": saved})


@guild_api
async def _api_chat_playground_post(
    request: web.Request, guild_id: int
) -> web.Response:
    """Simula qué habría generado el motor de chat (triggers y la decisión
    frase-vs-Markov) y evalúa las configuraciones reales activas para un
    canal puntual -- overrides de channel_settings, packs de frases, triggers,
    GIFs, reacciones y reglas de entrega incluidos. Nunca manda nada a Discord
    ni toca corpus/contadores/cooldowns reales, ver simulate_message en
    cogs/chat.py.
    """
    ip = _client_ip(request)
    if not _rate_ok(_rate_playground, ip, 20):
        return web.json_response({"error": "demasiadas solicitudes"}, status=429)
    data = await _json_body(request)
    if data is None:
        return web.json_response({"error": "body inválido"}, status=400)
    # Recortado al máximo real de un mensaje de Discord si se envía texto opcional
    message_text = (data.get("message") or "").strip()[:4000]
    channel_id = _to_int(data.get("channel_id"))
    if channel_id is None:
        return web.json_response({"error": "channel_id inválido"}, status=400)

    guild = _bot_guild(request, guild_id)
    channel = guild.get_channel(channel_id)
    if channel is None and hasattr(guild, "get_thread"):
        channel = guild.get_thread(channel_id)
    if channel is None:
        return web.json_response(
            {"error": "el canal no existe en este servidor"}, status=400
        )

    # Validar permisos y elegibilidad en tiempo real mediante la regla centralizada
    is_eligible, ineligible_reason = await is_channel_eligible_for_chat_simulation(
        guild_id, channel, guild
    )
    if not is_eligible:
        return web.json_response(
            {"error": f"Purgito no puede utilizar este canal: {ineligible_reason}."},
            status=403,
        )

    # El admin que prueba el playground hace de "autor" para {{user.*}}: se
    # busca su Member real (para que {{user.mention}} sea el suyo) y si no
    # se puede resolver (permisos, caché del bot) se cae a un placeholder
    # en vez de romper la simulación por eso.
    session = await get_session(request)
    member = guild.get_member(int(session["user_id"]))
    author = member or SimpleNamespace(
        mention=f"<@{session['user_id']}>",
        display_name=str(session.get("username") or "tú"),
    )

    # Configuraciones y estado del servidor evaluados en modo sandbox
    settings = await get_effective_chat_settings(guild_id, channel_id)
    is_ignored = await is_channel_ignored(guild_id, channel_id)
    corpus_allowed = await is_corpus_allowed(guild_id, channel_id)
    channel_corpus_count = await count_corpus_messages(guild_id, channel_id)
    guild_corpus_count = await count_guild_corpus_messages(guild_id)
    triggers = await list_channel_triggers(guild_id, channel_id)
    all_packs = await list_frase_packs(guild_id)
    effective_pack_id = await get_effective_frase_pool(guild_id, channel_id)
    reaction_pool = await list_reaction_pool(guild_id)
    gif_total = await count_gif_urls(guild_id)
    gif_prob = float(settings.get("gif_response_probability", 0.0) or 0.0)
    mention_channels = await list_mention_channels(guild_id)
    spontaneous_channels = await list_spontaneous_channels(guild_id)

    effective_pack_name = None
    if effective_pack_id:
        for p in all_packs:
            if p["id"] == effective_pack_id:
                effective_pack_name = p["name"]
                break

    # Simulación de generación espontánea según la lógica real de Purgito:
    # 1. Roll para GIF espontáneo
    is_gif_result = False
    simulated_gif = None
    if gif_total >= MIN_GIFS_PER_GUILD and gif_prob > 0 and random.random() < gif_prob:
        gif_candidates = await get_random_gif_candidates(guild_id, limit=1)
        if gif_candidates:
            media_url = gif_candidates[0].get("media_url")
            if media_url and not media_url.lower().split("?")[0].endswith(
                (".png", ".jpg", ".jpeg", ".webp")
            ):
                simulated_gif = media_url
            else:
                simulated_gif = gif_candidates[0].get("url")
            if simulated_gif:
                is_gif_result = True

    if is_gif_result:
        sim_result = {
            "result_type": "gif",
            "gif_url": simulated_gif,
            "reason": "gif",
            "text": None,
            "would_respond": True,
            "avisos": [],
        }
    else:
        # 2. Generación Markov / Pack de frases obligatoria
        result = await simulate_message(
            guild_id,
            channel_id,
            message_text,
            author=author,
            channel=channel,
            guild=guild,
        )
        sim_result = {
            "result_type": "message",
            "gif_url": None,
            **result,
        }

    rules_evaluated = [
        {
            "id": "permissions",
            "label": "Permisos en Discord",
            "passed": True,
            "detail": "Lectura, envío de mensajes e historial verificados.",
        },
        {
            "id": "ignored_channel",
            "label": "Estado del canal",
            "passed": not is_ignored,
            "detail": "Canal activo (no silenciado)."
            if not is_ignored
            else "Canal silenciado en la configuración.",
        },
        {
            "id": "chat_enabled",
            "label": "Módulo de Chat",
            "passed": bool(settings.get("enabled")),
            "detail": "Chat habilitado para responder a menciones."
            if settings.get("enabled")
            else "Chat general desactivado.",
        },
        {
            "id": "mention_allowlist",
            "label": "Canal de menciones",
            "passed": (not mention_channels) or (channel_id in mention_channels),
            "detail": "Habilitado en todos los canales."
            if not mention_channels
            else (
                "Permitido en este canal."
                if channel_id in mention_channels
                else "Restringido a canales específicos."
            ),
        },
        {
            "id": "spontaneous_allowlist",
            "label": "Mensajes espontáneos",
            "passed": (not spontaneous_channels)
            or (channel_id in spontaneous_channels),
            "detail": f"Probabilidad {int(settings.get('auto_generate_probability', 0) * 100)}% cada {settings.get('auto_generate_every', 0)} msgs."
            if ((not spontaneous_channels) or (channel_id in spontaneous_channels))
            else "Restringido a canales específicos.",
        },
        {
            "id": "corpus_learning",
            "label": "Corpus de aprendizaje",
            "passed": corpus_allowed,
            "detail": f"Aprendizaje activo ({channel_corpus_count:,} msgs en este canal, {guild_corpus_count:,} en total)."
            if corpus_allowed
            else f"Aprendizaje desactivado ({channel_corpus_count:,} msgs guardados).",
        },
        {
            "id": "phrase_packs",
            "label": "Packs de mensajes",
            "passed": settings.get("frase_probability", 0) > 0,
            "detail": f"Pack activo: {effective_pack_name or 'Pool por defecto'} ({int(settings.get('frase_probability', 0) * 100)}% prob.)."
            if settings.get("frase_probability", 0) > 0
            else "Frases de pack desactivadas (0% prob.).",
        },
        {
            "id": "gifs",
            "label": "Respuestas con GIF",
            "passed": (
                settings.get("gif_response_probability", 0) > 0
                and gif_total >= MIN_GIFS_PER_GUILD
            ),
            "detail": f"{gif_total} GIFs en catálogo ({int(settings.get('gif_response_probability', 0) * 100)}% prob.)."
            if (
                settings.get("gif_response_probability", 0) > 0
                and gif_total >= MIN_GIFS_PER_GUILD
            )
            else (
                f"{gif_total} GIFs guardados con 0% de prob."
                if gif_total > 0
                else "Sin GIFs guardados en el servidor."
            ),
        },
    ]

    response_payload = {
        **sim_result,
        "channel_info": {
            "id": str(channel_id),
            "name": getattr(channel, "name", f"canal-{channel_id}"),
            "is_ignored": is_ignored,
            "is_corpus_allowed": corpus_allowed,
            "channel_corpus_count": channel_corpus_count,
            "guild_corpus_count": guild_corpus_count,
            "effective_pack_id": effective_pack_id,
            "effective_pack_name": effective_pack_name,
        },
        "settings": settings,
        "packs": [
            {
                "id": p["id"],
                "name": p["name"],
                "is_active_for_channel": (p["id"] == effective_pack_id),
            }
            for p in all_packs
        ],
        "triggers": [
            {
                "id": t["id"],
                "pattern": t["pattern"],
                "match_type": t["match_type"],
                "action": t["action"],
                "pack_id": t.get("pack_id"),
            }
            for t in triggers
        ],
        "gifs": {
            "total_count": gif_total,
            "probability": gif_prob,
        },
        "reactions": {
            "total_count": len(reaction_pool),
            "probability": settings.get("reaction_probability", 0),
        },
        "rules_evaluated": rules_evaluated,
    }

    return web.json_response(response_payload)


@guild_api
async def _api_chat_put(request: web.Request, guild_id: int) -> web.Response:
    data = await _json_body(request)
    if data is None or not isinstance(data.get("enabled"), bool):
        return web.json_response({"error": "body inválido"}, status=400)
    if "channel_id" not in data:
        # Dashboard nuevo: el toggle solo prende/apaga la respuesta a menciones,
        # sin pisar el chat_channel_id legacy que administra el panel viejo.
        await set_chat_enabled(guild_id, data["enabled"])
        await _log_audit(
            request,
            guild_id,
            "chat.settings_update",
            detail=f"enabled={data['enabled']}",
        )
        return web.json_response({"ok": True})
    channel_id = None
    if data.get("channel_id") is not None:
        channel_id = _to_int(data["channel_id"])
        if channel_id is None:
            return web.json_response({"error": "channel_id inválido"}, status=400)
    await set_chat_mode(guild_id, data["enabled"], channel_id)
    await _log_audit(
        request,
        guild_id,
        "chat.settings_update",
        detail=f"enabled={data['enabled']} channel_id={channel_id}",
    )
    return web.json_response({"ok": True})


# ---------------- API: corpus (canales ignorados) ----------------


# Allowlist positiva: estos endpoints operan sobre corpus_allowed_channels.
# Antes editaban ignored_channels con la lógica invertida (el dashboard mostraba
# "canales donde aprende" y guardaba "canales ignorados"), que era imposible de
# leer y no distinguía "no aprendo acá" de "acá estoy completamente mudo".
# ignored_channels sigue existiendo como concepto aparte y se administra desde
# /settings en Discord.


@guild_api
async def _api_corpus_get(request: web.Request, guild_id: int) -> web.Response:
    guild = _bot_guild(request, guild_id)
    # Los ignorados viajan aparte para que el dashboard pueda marcarlos: están
    # excluidos del corpus pase lo que pase, y elegirlos acá no haría nada.
    ignored = set(await list_ignored_channels(guild_id))
    channels = [
        {"id": str(cid), "name": _channel_name(guild, cid)}
        for cid in await list_corpus_channels(guild_id)
    ]
    return web.json_response(
        {
            "channels": channels,
            "ignored": [str(cid) for cid in sorted(ignored)],
            "retention_days": learning_notice.retention_days(),
            "notice_version": learning_notice.NOTICE_VERSION,
        }
    )


@guild_api
async def _api_corpus_post(request: web.Request, guild_id: int) -> web.Response:
    data = await _json_body(request)
    channel_id = _to_int(data.get("channel_id")) if data else None
    if channel_id is None:
        return web.json_response({"error": "channel_id inválido"}, status=400)
    guild = _bot_guild(request, guild_id)
    channel = guild.get_channel(channel_id)
    if channel is None:
        return web.json_response(
            {"error": "el canal no existe en este servidor"}, status=400
        )
    if getattr(channel, "is_nsfw", lambda: False)():
        return web.json_response(
            {"error": "no se pueden agregar canales nsfw al corpus"}, status=400
        )
    if not await _member_can_view_channel(request, guild, channel):
        return web.json_response({"error": "no tienes acceso a ese canal"}, status=403)
    # Activar el aprendizaje exige confirmar el aviso vigente (el dashboard lo muestra antes de llamar).
    if data.get("confirm_learning") != learning_notice.NOTICE_VERSION:
        return web.json_response(
            {
                "error": "hace falta confirmar el aviso de aprendizaje",
                "code": "learning_confirmation_required",
                "notice_version": learning_notice.NOTICE_VERSION,
            },
            status=409,
        )
    added = await add_corpus_channel(guild_id, channel_id)
    if added:
        await _log_audit(
            request,
            guild_id,
            "corpus.add",
            detail=learning_notice.audit_detail(channel_id, "dashboard"),
        )
    return web.json_response({"added": added})


@guild_api
async def _api_corpus_delete(request: web.Request, guild_id: int) -> web.Response:
    channel_id = _to_int(request.match_info.get("channel_id"))
    if channel_id is None:
        return web.json_response({"error": "channel_id inválido"}, status=400)
    removed = await remove_corpus_channel(guild_id, channel_id)
    if removed:
        await _log_audit(
            request, guild_id, "corpus.remove", detail=f"channel_id={channel_id}"
        )
    return web.json_response({"removed": removed})


@guild_api
async def _api_corpus_amnesia_post(request: web.Request, guild_id: int) -> web.Response:
    """ "Amnesia": borra el corpus (mensajes + estilo por usuario) de las
    últimas 24 horas del guild. Irreversible -- la confirmación vive en el
    dashboard, acá se ejecuta sin preguntar de nuevo."""
    if not _rate_ok(_rate_delete, _client_ip(request), 3):
        return web.json_response({"error": "demasiadas solicitudes"}, status=429)
    deleted = await delete_recent_corpus(guild_id, hours=24)
    generation.reset_guild_caches(guild_id)
    await _log_audit(
        request,
        guild_id,
        "corpus.amnesia",
        detail=(
            f"corpus_messages={deleted['corpus_messages']} "
            f"user_corpus={deleted['user_corpus']}"
        ),
    )
    return web.json_response({"deleted": deleted})


# ---------------- API: roles exentos del límite de menciones ----------------


@guild_api
async def _api_exempt_roles_get(request: web.Request, guild_id: int) -> web.Response:
    guild = _bot_guild(request, guild_id)
    roles = []
    for rid in await list_exempt_roles(guild_id):
        role = guild.get_role(rid) if guild else None
        roles.append({"id": str(rid), "name": getattr(role, "name", None)})
    return web.json_response({"roles": roles})


@guild_api
async def _api_exempt_roles_post(request: web.Request, guild_id: int) -> web.Response:
    data = await _json_body(request)
    role_id = _to_int(data.get("role_id")) if data else None
    if role_id is None:
        return web.json_response({"error": "role_id inválido"}, status=400)
    added = await add_exempt_role(guild_id, role_id)
    if added:
        await _log_audit(
            request, guild_id, "exempt_roles.add", detail=f"role_id={role_id}"
        )
    return web.json_response({"added": added})


@guild_api
async def _api_exempt_roles_delete(request: web.Request, guild_id: int) -> web.Response:
    role_id = _to_int(request.match_info.get("role_id"))
    if role_id is None:
        return web.json_response({"error": "role_id inválido"}, status=400)
    removed = await remove_exempt_role(guild_id, role_id)
    if removed:
        await _log_audit(
            request, guild_id, "exempt_roles.remove", detail=f"role_id={role_id}"
        )
    return web.json_response({"removed": removed})


# --------------- API: canales exentos del límite de menciones ---------------
# Mismo concepto que los roles exentos, por canal (#bot-testing y similares).


@guild_api
async def _api_exempt_channels_get(request: web.Request, guild_id: int) -> web.Response:
    guild = _bot_guild(request, guild_id)
    channels = [
        {"id": str(cid), "name": _channel_name(guild, cid)}
        for cid in await list_exempt_channels(guild_id)
    ]
    return web.json_response({"channels": channels})


@guild_api
async def _api_exempt_channels_post(
    request: web.Request, guild_id: int
) -> web.Response:
    data = await _json_body(request)
    channel_id = _to_int(data.get("channel_id")) if data else None
    if channel_id is None:
        return web.json_response({"error": "channel_id inválido"}, status=400)
    added = await add_exempt_channel(guild_id, channel_id)
    if added:
        await _log_audit(
            request,
            guild_id,
            "exempt_channels.add",
            detail=f"channel_id={channel_id}",
        )
    return web.json_response({"added": added})


@guild_api
async def _api_exempt_channels_delete(
    request: web.Request, guild_id: int
) -> web.Response:
    channel_id = _to_int(request.match_info.get("channel_id"))
    if channel_id is None:
        return web.json_response({"error": "channel_id inválido"}, status=400)
    removed = await remove_exempt_channel(guild_id, channel_id)
    if removed:
        await _log_audit(
            request,
            guild_id,
            "exempt_channels.remove",
            detail=f"channel_id={channel_id}",
        )
    return web.json_response({"removed": removed})


# ---------------- API: usuarios excluidos ----------------


@guild_api
async def _api_excluded_users_get(request: web.Request, guild_id: int) -> web.Response:
    """Lista todos los usuarios excluidos de interacción y/o aprendizaje en este servidor."""
    guild = _bot_guild(request, guild_id)
    exclusions = await list_excluded_users(guild_id)
    users = []
    for exc in exclusions:
        uid = exc["user_id"]
        member = guild.get_member(uid) if guild else None
        user_name = None
        avatar_url = None
        if member:
            user_name = member.display_name
            avatar_url = (
                str(member.display_avatar.url) if member.display_avatar else None
            )
        else:
            user_obj = request.app["bot"].get_user(uid)
            if user_obj:
                user_name = user_obj.display_name
                avatar_url = (
                    str(user_obj.display_avatar.url)
                    if user_obj.display_avatar
                    else None
                )

        users.append(
            {
                "user_id": str(uid),
                "user_name": user_name or f"Usuario ({uid})",
                "avatar_url": avatar_url,
                "exclude_interaction": exc["exclude_interaction"],
                "exclude_learning": exc["exclude_learning"],
                "created_at": exc["created_at"],
            }
        )
    return web.json_response({"users": users})


@guild_api
async def _api_excluded_users_post(request: web.Request, guild_id: int) -> web.Response:
    """Añade o actualiza la exclusión de un usuario en este servidor."""
    data = await _json_body(request)
    if data is None:
        return web.json_response({"error": "body inválido"}, status=400)
    user_id = _to_int(data.get("user_id"))
    if user_id is None or user_id <= 0:
        return web.json_response({"error": "user_id inválido"}, status=400)

    guild = _bot_guild(request, guild_id)
    if request.app["bot"].user and user_id == request.app["bot"].user.id:
        return web.json_response(
            {"error": "no se puede excluir al propio bot"}, status=400
        )

    # Validar que el usuario pertenece al servidor (o resolverlo)
    member = guild.get_member(user_id) if guild else None
    if member is None and guild:
        try:
            member = await guild.fetch_member(user_id)
        except Exception:
            member = None
    if member is None:
        return web.json_response(
            {"error": "el usuario no pertenece a este servidor"}, status=400
        )

    exclude_interaction = bool(data.get("exclude_interaction", False))
    exclude_learning = bool(data.get("exclude_learning", False))

    if not exclude_interaction and not exclude_learning:
        return web.json_response(
            {"error": "debes seleccionar al menos un tipo de exclusión"}, status=400
        )

    saved = await set_user_exclusion(
        guild_id, user_id, exclude_interaction, exclude_learning
    )
    generation.reset_guild_caches(guild_id)
    await _log_audit(
        request,
        guild_id,
        "excluded_users.add",
        detail=f"user_id={user_id} interaction={exclude_interaction} learning={exclude_learning}",
    )
    return web.json_response(
        {
            "ok": True,
            "saved": {
                "user_id": str(user_id),
                "user_name": member.display_name,
                "avatar_url": str(member.display_avatar.url)
                if member.display_avatar
                else None,
                "exclude_interaction": saved["exclude_interaction"],
                "exclude_learning": saved["exclude_learning"],
            },
        }
    )


@guild_api
async def _api_excluded_users_put(request: web.Request, guild_id: int) -> web.Response:
    """Actualiza la exclusión de un usuario."""
    user_id = _to_int(request.match_info.get("user_id"))
    if user_id is None or user_id <= 0:
        return web.json_response({"error": "user_id inválido"}, status=400)
    data = await _json_body(request)
    if data is None:
        return web.json_response({"error": "body inválido"}, status=400)

    exclude_interaction = bool(data.get("exclude_interaction", False))
    exclude_learning = bool(data.get("exclude_learning", False))

    saved = await set_user_exclusion(
        guild_id, user_id, exclude_interaction, exclude_learning
    )
    generation.reset_guild_caches(guild_id)
    await _log_audit(
        request,
        guild_id,
        "excluded_users.update",
        detail=f"user_id={user_id} interaction={exclude_interaction} learning={exclude_learning}",
    )
    return web.json_response(
        {
            "ok": True,
            "saved": {
                "user_id": str(user_id),
                "exclude_interaction": saved["exclude_interaction"],
                "exclude_learning": saved["exclude_learning"],
            },
        }
    )


@guild_api
async def _api_excluded_users_delete(
    request: web.Request, guild_id: int
) -> web.Response:
    """Elimina la exclusión de un usuario en este servidor."""
    user_id = _to_int(request.match_info.get("user_id"))
    if user_id is None or user_id <= 0:
        return web.json_response({"error": "user_id inválido"}, status=400)
    removed = await remove_user_exclusion(guild_id, user_id)
    if removed:
        generation.reset_guild_caches(guild_id)
        await _log_audit(
            request,
            guild_id,
            "excluded_users.remove",
            detail=f"user_id={user_id}",
        )
    return web.json_response({"removed": removed})


@guild_api
async def _api_members_search(request: web.Request, guild_id: int) -> web.Response:
    """Busca miembros en el servidor por nombre o ID para el selector de exclusión."""
    q = (request.query.get("q") or "").strip()
    guild = _bot_guild(request, guild_id)
    if not q:
        return web.json_response({"members": []})

    results = []
    # Si es un ID numérico, buscar directo por ID
    if q.isdigit():
        uid = int(q)
        member = guild.get_member(uid) if guild else None
        if member is None and guild:
            try:
                member = await guild.fetch_member(uid)
            except Exception:
                member = None
        if member and not member.bot:
            results.append(
                {
                    "id": str(member.id),
                    "name": member.display_name,
                    "avatar_url": str(member.display_avatar.url)
                    if member.display_avatar
                    else None,
                }
            )
            return web.json_response({"members": results})

    # Si es texto, buscar en miembros cacheados o query_members
    if guild:
        for m in guild.members:
            if m.bot:
                continue
            if q.lower() in m.display_name.lower() or q.lower() in m.name.lower():
                results.append(
                    {
                        "id": str(m.id),
                        "name": m.display_name,
                        "avatar_url": str(m.display_avatar.url)
                        if m.display_avatar
                        else None,
                    }
                )
                if len(results) >= 10:
                    break

        if len(results) < 5 and hasattr(guild, "query_members"):
            try:
                queried = await guild.query_members(query=q, limit=10)
                seen = {r["id"] for r in results}
                for m in queried:
                    if m.bot or str(m.id) in seen:
                        continue
                    results.append(
                        {
                            "id": str(m.id),
                            "name": m.display_name,
                            "avatar_url": str(m.display_avatar.url)
                            if m.display_avatar
                            else None,
                        }
                    )
                    if len(results) >= 10:
                        break
            except Exception:
                pass

    return web.json_response({"members": results[:10]})


# ---------------- API: dashboard nuevo (chat-channels, updates, stats, estilo) --

# Dos allowlists independientes desde que se separó "habla espontáneamente"
# de "responde a menciones" — ver spontaneous_channels/mention_channels en
# db.py. Reemplazan al viejo /settings/chat-channels (un solo concepto), que
# ya no se registra.


@guild_api
async def _api_spontaneous_channels_get(
    request: web.Request, guild_id: int
) -> web.Response:
    guild = _bot_guild(request, guild_id)
    channels = [
        {"id": str(cid), "name": _channel_name(guild, cid)}
        for cid in await list_spontaneous_channels(guild_id)
    ]
    return web.json_response({"channels": channels})


@guild_api
async def _api_spontaneous_channels_post(
    request: web.Request, guild_id: int
) -> web.Response:
    data = await _json_body(request)
    channel_id = _to_int(data.get("channel_id")) if data else None
    if channel_id is None:
        return web.json_response({"error": "channel_id inválido"}, status=400)
    added = await add_spontaneous_channel(guild_id, channel_id)
    if added:
        await _log_audit(
            request,
            guild_id,
            "spontaneous_channels.add",
            detail=f"channel_id={channel_id}",
        )
    return web.json_response({"added": added})


@guild_api
async def _api_spontaneous_channels_delete(
    request: web.Request, guild_id: int
) -> web.Response:
    channel_id = _to_int(request.match_info.get("channel_id"))
    if channel_id is None:
        return web.json_response({"error": "channel_id inválido"}, status=400)
    removed = await remove_spontaneous_channel(guild_id, channel_id)
    if removed:
        await _log_audit(
            request,
            guild_id,
            "spontaneous_channels.remove",
            detail=f"channel_id={channel_id}",
        )
    return web.json_response({"removed": removed})


@guild_api
async def _api_mention_channels_get(
    request: web.Request, guild_id: int
) -> web.Response:
    guild = _bot_guild(request, guild_id)
    channels = [
        {"id": str(cid), "name": _channel_name(guild, cid)}
        for cid in await list_mention_channels(guild_id)
    ]
    return web.json_response({"channels": channels})


@guild_api
async def _api_mention_channels_post(
    request: web.Request, guild_id: int
) -> web.Response:
    data = await _json_body(request)
    channel_id = _to_int(data.get("channel_id")) if data else None
    if channel_id is None:
        return web.json_response({"error": "channel_id inválido"}, status=400)
    added = await add_mention_channel(guild_id, channel_id)
    if added:
        await _log_audit(
            request, guild_id, "mention_channels.add", detail=f"channel_id={channel_id}"
        )
    return web.json_response({"added": added})


@guild_api
async def _api_mention_channels_delete(
    request: web.Request, guild_id: int
) -> web.Response:
    channel_id = _to_int(request.match_info.get("channel_id"))
    if channel_id is None:
        return web.json_response({"error": "channel_id inválido"}, status=400)
    removed = await remove_mention_channel(guild_id, channel_id)
    if removed:
        await _log_audit(
            request,
            guild_id,
            "mention_channels.remove",
            detail=f"channel_id={channel_id}",
        )
    return web.json_response({"removed": removed})


@guild_api
async def _api_updates_get(request: web.Request, guild_id: int) -> web.Response:
    channel_id = await get_updates_channel(guild_id)
    guild = _bot_guild(request, guild_id)
    status_info = check_updates_channel_permissions(guild, channel_id)
    return web.json_response(status_info)


@guild_api
async def _api_updates_put(request: web.Request, guild_id: int) -> web.Response:
    data = await _json_body(request)
    if data is None:
        return web.json_response({"error": "body inválido"}, status=400)

    guild = _bot_guild(request, guild_id)
    if guild is None:
        return web.json_response({"error": "servidor no disponible"}, status=400)

    previous_channel_id = await get_updates_channel(guild_id)
    if previous_channel_id is None:
        previous_detail = "channel_id=None (desvinculado)"
    else:
        previous_channel = guild.get_channel(previous_channel_id)
        previous_detail = (
            f"channel_id={previous_channel_id} "
            f"channel_name={previous_channel.name if previous_channel else None}"
        )

    raw_channel_id = data.get("channel_id")
    if raw_channel_id is None or raw_channel_id == "":
        await set_updates_channel(guild_id, None)
        await _log_audit(
            request,
            guild_id,
            "updates_channel.set",
            detail="channel_id=None (desvinculado)",
            previous_detail=previous_detail,
        )
        return web.json_response(
            {"ok": True, "channel_id": None, "status": "no_channel"}
        )

    channel_id = _to_int(raw_channel_id)
    if channel_id is None:
        return web.json_response({"error": "channel_id inválido"}, status=400)

    status_info = check_updates_channel_permissions(guild, channel_id)
    if not status_info["can_publish"]:
        if status_info["status"] == "missing_permissions":
            labels = ", ".join(status_info["missing_permissions_labels"])
            error_msg = (
                f"Purgito no puede enviar mensajes en este canal. "
                f"Concede los permisos requeridos ({labels}) en Discord e inténtalo nuevamente."
            )
        elif status_info["status"] == "not_found":
            error_msg = f"El canal con ID {channel_id} no existe en este servidor."
        elif status_info["status"] == "invalid_type":
            error_msg = status_info["details"]
        else:
            error_msg = status_info["details"]
        return web.json_response(
            {
                "error": error_msg,
                "status": status_info["status"],
                "missing_permissions": status_info.get("missing_permissions", []),
                "missing_permissions_labels": status_info.get(
                    "missing_permissions_labels", []
                ),
            },
            status=400,
        )

    await set_updates_channel(guild_id, channel_id)
    channel_name = status_info.get("channel_name")
    await _log_audit(
        request,
        guild_id,
        "updates_channel.set",
        detail=f"channel_id={channel_id} channel_name={channel_name}",
        previous_detail=previous_detail,
    )
    return web.json_response(
        {
            "ok": True,
            "channel_id": str(channel_id),
            "status": status_info["status"],
            "channel_name": channel_name,
        }
    )


@guild_api
async def _api_prefix_get(request: web.Request, guild_id: int) -> web.Response:
    """Prefijo de comandos de texto (tab Servidor del dashboard). El prefijo
    de palabra ("purgito ") no es custom por guild -- ver bot.py:get_prefix."""
    custom = await get_guild_prefix(guild_id)
    return web.json_response(
        {
            "prefix": custom or DEFAULT_COMMAND_PREFIX,
            "is_custom": custom is not None,
            "default_prefix": DEFAULT_COMMAND_PREFIX,
            "max_length": MAX_CUSTOM_PREFIX_LENGTH,
        }
    )


@guild_api
async def _api_prefix_put(request: web.Request, guild_id: int) -> web.Response:
    data = await _json_body(request)
    if data is None:
        return web.json_response({"error": "body inválido"}, status=400)

    previous_prefix = (await get_guild_prefix(guild_id)) or DEFAULT_COMMAND_PREFIX

    raw_prefix = data.get("prefix")
    if raw_prefix is None or raw_prefix == "":
        await set_guild_prefix(guild_id, None)
        await _log_audit(
            request,
            guild_id,
            "prefix.reset",
            detail=DEFAULT_COMMAND_PREFIX,
            previous_detail=previous_prefix,
        )
        return web.json_response({"ok": True, "prefix": DEFAULT_COMMAND_PREFIX})

    if not isinstance(raw_prefix, str):
        return web.json_response({"error": "prefijo inválido"}, status=400)
    prefix = raw_prefix.strip()
    if not prefix or len(prefix) > MAX_CUSTOM_PREFIX_LENGTH:
        return web.json_response(
            {
                "error": f"el prefijo tiene que tener entre 1 y {MAX_CUSTOM_PREFIX_LENGTH} caracteres"
            },
            status=400,
        )
    if any(c.isspace() for c in prefix):
        return web.json_response(
            {"error": "el prefijo no puede tener espacios"}, status=400
        )

    await set_guild_prefix(guild_id, prefix)
    await _log_audit(
        request, guild_id, "prefix.set", detail=prefix, previous_detail=previous_prefix
    )
    return web.json_response({"ok": True, "prefix": prefix})


@guild_api
async def _api_manager_role_get(request: web.Request, guild_id: int) -> web.Response:
    """Rol de Discord elegido como "Gestor" (tab Servidor → General):
    cualquier miembro con ese rol entra al dashboard con el acceso reducido
    de guild_api_manager, sin necesitar MANAGE_GUILD. Admin-only a
    propósito: delegar quién es Gestor es en sí una decisión de admin real,
    no algo que un Gestor pueda tocar (ver check_guild_manager_access)."""
    role_id = await get_manager_role(guild_id)
    role_name = None
    if role_id is not None:
        guild = _bot_guild(request, guild_id)
        role = guild.get_role(role_id) if guild else None
        role_name = role.name if role else None
    return web.json_response(
        {
            "role_id": str(role_id) if role_id is not None else None,
            "role_name": role_name,
        }
    )


@guild_api
async def _api_manager_role_put(request: web.Request, guild_id: int) -> web.Response:
    data = await _json_body(request)
    if data is None:
        return web.json_response({"error": "body inválido"}, status=400)

    previous_role_id = await get_manager_role(guild_id)
    previous_role_name = None
    if previous_role_id is not None:
        previous_guild = _bot_guild(request, guild_id)
        previous_role = (
            previous_guild.get_role(previous_role_id) if previous_guild else None
        )
        previous_role_name = previous_role.name if previous_role else None
    previous_detail = previous_role_name or "ninguno"

    raw_role_id = data.get("role_id")
    if raw_role_id is None or raw_role_id == "":
        await set_manager_role(guild_id, None)
        await _log_audit(
            request,
            guild_id,
            "manager_role.clear",
            detail="ninguno",
            previous_detail=previous_detail,
        )
        return web.json_response({"ok": True, "role_id": None})

    role_id = _to_int(raw_role_id)
    if role_id is None:
        return web.json_response({"error": "role_id inválido"}, status=400)

    guild = _bot_guild(request, guild_id)
    if guild is None:
        return web.json_response(
            {"error": "el bot no está en ese servidor"}, status=404
        )
    role = guild.get_role(role_id)
    if role is None:
        return web.json_response(
            {"error": "ese rol no existe en este servidor"}, status=400
        )
    # @everyone (role.id == guild.id en el modelo de Discord) le daría acceso
    # de Gestor a TODO el servidor con un solo click -- un error de
    # configuración fácil de cometer sin querer, no solo un ataque, así que
    # se bloquea acá en vez de confiar en que el admin se dé cuenta solo.
    if role.id == guild.id:
        return web.json_response(
            {
                "error": "no puedes elegir @everyone: le daría acceso de Gestor a todo el servidor"
            },
            status=400,
        )
    # Rol gestionado por una integración (bot, Nitro Booster, etc.): Discord
    # se lo asigna/quita solo por motivos ajenos a "quién administra
    # contenido acá", así que tampoco es una elección segura.
    if role.managed:
        return web.json_response(
            {
                "error": "ese rol lo gestiona una integración (bot, Nitro Booster, etc.) y no se puede elegir como Gestor"
            },
            status=400,
        )

    await set_manager_role(guild_id, role_id)
    await _log_audit(
        request,
        guild_id,
        "manager_role.set",
        detail=role.name,
        previous_detail=previous_detail,
    )
    return web.json_response(
        {"ok": True, "role_id": str(role_id), "role_name": role.name}
    )


@guild_api
async def _api_stats(request: web.Request, guild_id: int) -> web.Response:
    """Métricas del bot en el guild para la tab INICIO del dashboard.

    Dos familias distintas en la misma respuesta: los **estados** (cuánto tiene
    guardado y de dónde lee ahora mismo) y los **logs** (`counters`), que son
    acumulados históricos de lo que el bot mandó.
    """
    guild = _bot_guild(request, guild_id)
    text_channels = list(getattr(guild, "text_channels", []))
    # Las 9 son independientes entre sí (ninguna necesita el resultado de
    # otra) -- gather() las reparte entre las conexiones del pool de
    # PostgreSQL y corren en paralelo de verdad, en vez de pagar el
    # ida-y-vuelta de a una por vez como con 9 awaits en serie.
    (
        per_channel,
        ignored_list,
        mention_channels,
        corpus_channels_list,
        corpus_total,
        counters,
        reaction_pool,
        gifs_total,
        frases,
        frase_packs,
        embed_templates,
        channel_triggers,
        announcements_quota,
    ) = await asyncio.gather(
        count_corpus_by_channel(guild_id),
        list_ignored_channels(guild_id),
        list_mention_channels(guild_id),
        list_corpus_channels(guild_id),
        count_guild_corpus_messages(guild_id),
        get_counters(guild_id),
        list_reaction_pool(guild_id),
        count_gif_urls(guild_id),
        list_frases_especiales(guild_id),
        list_frase_packs(guild_id),
        list_embed_templates(guild_id),
        list_guild_triggers(guild_id),
        get_scheduled_announcements_quota(guild_id),
    )
    announcements_count, announcements_limit, _ = announcements_quota
    ignored = set(ignored_list)
    corpus_channels = set(corpus_channels_list)
    return web.json_response(
        {
            "corpus_total": corpus_total,
            # Canales que el bot lee = allowlist del corpus, menos ignorados y
            # NSFW -- el mismo criterio que aplica _save_message_to_corpus en
            # cogs/chat.py. Lista vacía de corpus_allowed_channels = no lee
            # ninguno, no "todos menos los ignorados".
            "reading_channels": len(
                [
                    c
                    for c in text_channels
                    if c.id in corpus_channels
                    and c.id not in ignored
                    and not c.is_nsfw()
                ]
            ),
            "text_channels": len(text_channels),
            # Lista vacía = responde en todos (ver mention_channels en cogs/chat.py).
            "reply_channels": len(mention_channels) or len(text_channels),
            "counters": counters,
            "corpus_by_channel": [
                {
                    "channel_id": str(r["channel_id"]),
                    "name": _channel_name(guild, r["channel_id"]),
                    "count": r["count"],
                }
                for r in per_channel[:8]
            ],
            "reactions": len(reaction_pool),
            "gifs": gifs_total,
            "frases": len(frases),
            "frase_packs": len(frase_packs),
            "embed_templates": len(embed_templates),
            "channel_triggers": len(channel_triggers),
            "announcements": announcements_count,
            "member_count": getattr(guild, "member_count", None),
            # Denominadores de las tarjetas de estado: sin esto el dashboard
            # muestra "14.982 mensajes" sin decir que el tope está en 15.000 y
            # que a partir de ahí se van borrando los más viejos en silencio.
            # frase_packs/embed_templates/channel_triggers/announcements se
            # sumaron acá para que Estadísticas y el punto de cupo de la
            # sidebar (loadQuotaAlerts) puedan avisar de esos 4 también --
            # antes solo cubrían corpus/gifs/frases, así que un servidor free
            # con el tope de anuncios (3) no tenía ninguna señal antes de que
            # el alta del cuarto se rechazara en el propio módulo de Anuncios.
            "limits": {
                "corpus_total": corpus_total_limit(guild_id),
                "corpus_per_channel": corpus_channel_limit(guild_id),
                "gifs": gifs_limit(guild_id),
                "frases": frases_limit(guild_id),
                "frase_packs": frase_pack_limit(guild_id),
                "embed_templates": embed_template_limit(guild_id),
                "channel_triggers": channel_triggers_limit(guild_id),
                "announcements": announcements_limit,
            },
        }
    )


@guild_api
async def _api_stats_activity(request: web.Request, guild_id: int) -> web.Response:
    """Actividad reciente del corpus para la tab Estadísticas del dashboard:
    mensajes por día (últimos 14), quién alimenta más el corpus y las
    palabras más frecuentes. Separado de _api_stats porque tokenizar una
    muestra del corpus es más caro que el resto de las métricas de esa tab,
    que se piden mucho más seguido (cada vez que se abre el dashboard)."""
    sample = await get_corpus_messages(guild_id, limit=5000)
    return web.json_response(
        {
            "by_day": await count_corpus_messages_by_day(guild_id, days=14),
            "top_contributors": [
                {
                    "author_id": str(c["author_id"]),
                    "author_name": c["author_name"],
                    "count": c["count"],
                }
                for c in await top_corpus_contributors(guild_id, limit=5)
            ],
            "top_words": generation.top_corpus_words(sample, limit=15),
        }
    )


@guild_api
async def _api_learning(request: web.Request, guild_id: int) -> web.Response:
    """Panel «Aprendizaje» de la pestaña Estadísticas. Solo agregados: conteos
    por día y por canal, y la proyección de expiración. No devuelve contenido
    de mensajes, autores ni nada sobre derechos de privacidad. No consulta el
    historial de Discord: lo aprendido se lee de corpus_messages."""
    guild = _bot_guild(request, guild_id)
    retention = env_int("CORPUS_RETENTION_DAYS", 30)
    now = datetime.now(timezone.utc)
    since = (now - timedelta(days=retention)).strftime("%Y-%m-%d %H:%M:%S")
    (
        per_channel,
        ignored_list,
        corpus_channels_list,
        corpus_total,
        daily_rows,
        first_at,
    ) = await asyncio.gather(
        count_corpus_by_channel(guild_id),
        list_ignored_channels(guild_id),
        list_corpus_channels(guild_id),
        count_guild_corpus_messages(guild_id),
        learning_daily_counts(
            guild_id, since, learning_stats.ORGANIC_LAG_SECONDS * 1000
        ),
        learning_first_created_at(guild_id),
    )
    ignored = set(ignored_list)
    counts = {int(r["channel_id"]): r["count"] for r in per_channel}
    text_channels = {c.id: c for c in getattr(guild, "text_channels", [])}
    channels = []
    for cid in corpus_channels_list:
        ch = text_channels.get(cid)
        if cid in ignored:
            status = "ignored"
        elif ch is not None and ch.is_nsfw():
            status = "nsfw"
        else:
            status = "active"
        channels.append(
            {
                "channel_id": str(cid),
                "name": _channel_name(guild, cid),
                "count": counts.get(cid, 0),
                "status": status,
            }
        )
    channels.sort(key=lambda c: -c["count"])
    daily = {}
    organic = {}
    for r in daily_rows:
        d = date.fromisoformat(r["day"])
        daily[d] = r["total"]
        organic[d] = r["organic"]
    today = now.date()
    window = []
    for k in range(13, -1, -1):
        d = today - timedelta(days=k)
        t = daily.get(d, 0)
        o = organic.get(d, 0)
        window.append({"day": d.isoformat(), "learned": t, "organic": o, "bulk": t - o})
    threshold = learning_stats.MARKOV_MIN_CORPUS
    return web.json_response(
        {
            "min_corpus": threshold,
            "retention_days": retention,
            "corpus_total": corpus_total,
            "markov_available": corpus_total >= threshold,
            "missing": max(0, threshold - corpus_total),
            "first_learned_at": first_at,
            "channels": channels,
            "daily": window,
            "expiry": learning_stats.expiry_schedule(daily, today, retention=retention),
            "projection": learning_stats.build_projection(
                daily, organic, today, threshold=threshold, retention=retention
            ),
        }
    )


# ---------------- API: audit log ----------------


@guild_api
async def _api_audit_log_get(request: web.Request, guild_id: int) -> web.Response:
    """Últimas mutaciones de config del guild, con soporte de búsqueda,
    filtros por usuario, acción y fechas, paginado por cursor (id descendente)
    para el tab HISTORIAL del dashboard."""
    limit = _to_int(request.query.get("limit")) or 10
    limit = max(1, min(limit, 50))
    before_id = _to_int(request.query.get("before_id"))
    user_id = _to_int(request.query.get("user_id"))

    q = request.query.get("q")
    if q is not None:
        q = q.strip()[:100] or None

    action = request.query.get("action")
    if action is not None:
        action = action.strip()[:64] or None

    date_from = request.query.get("date_from") or request.query.get("from")
    if date_from is not None:
        date_from = date_from.strip()[:32] or None

    date_to = request.query.get("date_to") or request.query.get("to")
    if date_to is not None:
        date_to = date_to.strip()[:32] or None

    entries, has_more = await list_audit_log_page(
        guild_id,
        before_id=before_id,
        limit=limit,
        q=q,
        user_id=user_id,
        action=action,
        date_from=date_from,
        date_to=date_to,
    )
    users = await get_audit_log_users(guild_id) if before_id is None else []
    json_entries = [{**e, "user_id": str(e["user_id"])} for e in entries]
    json_users = [
        {"user_id": str(u["user_id"]), "user_name": u["user_name"]} for u in users
    ]
    return web.json_response(
        {
            "entries": json_entries,
            "has_more": has_more,
            "users": json_users,
        }
    )


_STYLE_MIME = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".gif": "image/gif",
    ".webp": "image/webp",
}


def _valid_r2_url(url) -> bool:
    # Avatar/banner del bot: imágenes que subió el propio panel, o sea del
    # bucket de imágenes (un link al bucket de GIFs no es una imagen de estilo).
    return r2.image_key_from_url(url) is not None


async def _r2_image_datauri(request: web.Request, url: str) -> str | None:
    """Baja una imagen ya subida a R2 y la vuelve data URI (formato que pide
    la API de Discord para avatar/banner)."""
    try:
        async with request.app["http"].get(url) as r:
            if r.status != 200:
                return None
            data = await r.read()
    except (aiohttp.ClientError, asyncio.TimeoutError):
        log.exception("No se pudo bajar %s de R2 para el estilo del bot", url)
        return None
    ext = _sniff_image(data)
    if ext is None:
        return None
    return f"data:{_STYLE_MIME[ext]};base64,{base64.b64encode(data).decode()}"


@guild_api
async def _api_style_get(request: web.Request, guild_id: int) -> web.Response:
    guild = _bot_guild(request, guild_id)
    me = guild.me
    style = await get_bot_style(guild_id)
    return web.json_response(
        {
            **style,
            "current_nick": (me.nick or me.name) if me else None,
            "current_avatar_url": str(me.display_avatar.url) if me else None,
        }
    )


@guild_api
async def _api_style_put(request: web.Request, guild_id: int) -> web.Response:
    """Aplica el estilo del bot en el guild: apodo vía Member.edit y
    avatar/banner por PATCH /guilds/{id}/members/@me con las imágenes que el
    modal ya subió a R2 (mismo uploader que el editor de embeds).

    Solo se tocan avatar/banner si la clave viene en el body (checkboxes
    "Editar Avatar"/"Editar Banner" del modal); null explícito = remover."""
    data = await _json_body(request)
    if data is None:
        return web.json_response({"error": "body inválido"}, status=400)
    nick = str(data.get("nick") or "").strip()[:32]
    guild = _bot_guild(request, guild_id)
    current = await get_bot_style(guild_id)
    profile_patch: dict = {}
    avatar_url = current["avatar_url"]
    banner_url = current["banner_url"]
    for key, field in (("avatar_url", "avatar"), ("banner_url", "banner")):
        if key not in data:
            continue
        url = data[key]
        if url is not None and not _valid_r2_url(url):
            return web.json_response(
                {"error": f"{key} inválida: sube la imagen desde el panel"}, status=400
            )
        if url is None:
            profile_patch[field] = None
        else:
            datauri = await _r2_image_datauri(request, url)
            if datauri is None:
                return web.json_response(
                    {"error": "no se pudo leer la imagen subida, intenta de nuevo"},
                    status=502,
                )
            profile_patch[field] = datauri
        if key == "avatar_url":
            avatar_url = url
        else:
            banner_url = url

    try:
        if guild.me and (guild.me.nick or "") != nick:
            await guild.me.edit(nick=nick or None)
    except discord.Forbidden:
        return web.json_response(
            {"error": "el bot no tiene permiso para cambiar su apodo en este servidor"},
            status=403,
        )
    except discord.HTTPException as e:
        return web.json_response(
            {"error": f"Discord rechazó el apodo: {e.text or e}"}, status=400
        )

    warning = None
    if profile_patch:
        # ponytail: request crudo — discord.py 2.7 no expone avatar/banner de
        # guild para bots; si Discord lo rechaza se guarda igual la URL (sirve
        # para el preview del panel) y se avisa por warning.
        try:
            await request.app["bot"].http.request(
                discord.http.Route(
                    "PATCH", "/guilds/{guild_id}/members/@me", guild_id=guild_id
                ),
                json=profile_patch,
            )
        except discord.HTTPException as e:
            warning = f"Discord no aceptó el avatar/banner: {e.text or e}"
            log.warning("PATCH members/@me falló en guild %s: %s", guild_id, e)

    await set_bot_style(guild_id, nick or None, avatar_url, banner_url)
    await _log_audit(
        request,
        guild_id,
        "style.update",
        detail=f"nick={nick or None!r} avatar={'avatar_url' in data} banner={'banner_url' in data}",
        previous_detail=f"nick={current['nick']!r}",
    )
    return web.json_response({"ok": True, "warning": warning})


# ---------------- API: reacciones ----------------


@guild_api_manager
async def _api_reacciones_get(request: web.Request, guild_id: int) -> web.Response:
    pool = await list_reaction_pool(guild_id)
    return web.json_response({"reactions": pool})


@guild_api_manager
async def _api_reacciones_post(request: web.Request, guild_id: int) -> web.Response:
    # A diferencia de frases/packs/triggers/embed templates, reaction_pool no
    # tiene cuota (MAX_*_PER_GUILD) -- es la única tabla de este estilo sin
    # ningún tope. Cada fila es ínfima y esto no toca el ThreadPoolExecutor,
    # así que no amerita una cuota nueva en limits.env (eso sí sería
    # funcionalidad nueva); el rate limit por IP alcanza para cerrar el hueco
    # (bucket propio, ver _rate_reacciones más arriba).
    if not _rate_ok(_rate_reacciones, _client_ip(request), 20):
        return web.json_response({"error": "demasiadas solicitudes"}, status=429)
    data = await _json_body(request)
    emoji = (data.get("emoji") or "").strip() if data else ""
    if not emoji:
        return web.json_response({"error": "emoji vacío"}, status=400)
    added = await add_reaction_to_pool(guild_id, emoji)
    if added:
        await _log_audit(request, guild_id, "reactions.add", detail=emoji)
    return web.json_response({"added": added})


@guild_api_manager
async def _api_reacciones_delete(request: web.Request, guild_id: int) -> web.Response:
    reaction_id = _to_int(request.match_info.get("reaction_id"))
    if reaction_id is None:
        return web.json_response({"error": "reaction_id inválido"}, status=400)
    removed = await remove_reaction_from_pool(guild_id, reaction_id)
    if removed:
        await _log_audit(
            request, guild_id, "reactions.remove", detail=f"reaction_id={reaction_id}"
        )
    return web.json_response({"removed": removed})


# ---------------- API: frases ----------------


@guild_api_manager
async def _api_frases_get(request: web.Request, guild_id: int) -> web.Response:
    frases = await list_frases_especiales(guild_id)
    return web.json_response(
        {
            "frases": [
                {
                    "id": f["id"],
                    "frase": f["frase"],
                    "user_name": f["user_name"],
                    "pack_id": f["pack_id"],
                }
                for f in frases
            ],
            "total": len(frases),
            "limit": frases_limit(guild_id),
        }
    )


@guild_api_manager
async def _api_frases_post(request: web.Request, guild_id: int) -> web.Response:
    data = await _json_body(request)
    frase = (data.get("frase") or "").strip() if data else ""
    if not frase:
        return web.json_response({"error": "frase vacía"}, status=400)
    pack_id = None
    if data and data.get("pack_id") is not None:
        pack_id = _to_int(data["pack_id"])
        if pack_id is None:
            return web.json_response({"error": "pack_id inválido"}, status=400)
    session = await get_session(request)
    added = await add_frase_especial(
        guild_id,
        int(session["user_id"]),
        str(session.get("username", "panel")),
        frase,
        pack_id=pack_id,
    )
    if added is None:
        return web.json_response(
            {
                "error": "límite de frases alcanzado, o ya existe una frase idéntica en ese pool"
            },
            status=409,
        )
    if added:
        await _log_audit(request, guild_id, "frases.add", detail=frase)
    return web.json_response({"added": added})


@guild_api_manager
async def _api_frases_delete(request: web.Request, guild_id: int) -> web.Response:
    frase_id = _to_int(request.match_info.get("frase_id"))
    if frase_id is None:
        return web.json_response({"error": "frase_id inválido"}, status=400)
    deleted = await delete_frase_especial(guild_id, frase_id)
    if deleted:
        await _log_audit(
            request, guild_id, "frases.remove", detail=f"frase_id={frase_id}"
        )
    return web.json_response({"deleted": deleted})


@guild_api_manager
async def _api_frases_patch(request: web.Request, guild_id: int) -> web.Response:
    """Edita el texto y/o el pack de una frase existente (pack_id null la vuelve al
    pool default del servidor)."""
    frase_id = _to_int(request.match_info.get("frase_id"))
    if frase_id is None:
        return web.json_response({"error": "frase_id inválido"}, status=400)
    data = await _json_body(request)
    if data is None or ("pack_id" not in data and "frase" not in data):
        return web.json_response(
            {"error": "se requiere al menos 'frase' o 'pack_id'"}, status=400
        )

    frase_text: str | None = None
    if "frase" in data:
        raw_frase = data.get("frase")
        if not isinstance(raw_frase, str) or not raw_frase.strip():
            return web.json_response({"error": "frase vacía"}, status=400)
        frase_text = raw_frase.strip()
        if len(frase_text) > 300:
            return web.json_response(
                {"error": "la frase no puede tener más de 300 caracteres"}, status=400
            )

    update_pack = "pack_id" in data
    pack_id: int | None = None
    if update_pack and data["pack_id"] is not None:
        pack_id = _to_int(data["pack_id"])
        if pack_id is None:
            return web.json_response({"error": "pack_id inválido"}, status=400)

    updated = await update_frase_especial(
        guild_id,
        frase_id,
        frase=frase_text,
        pack_id=pack_id,
        update_pack=update_pack,
    )
    if updated is None:
        return web.json_response(
            {"error": "ya existe una frase idéntica en ese pool"}, status=409
        )
    if updated:
        if frase_text is not None:
            await _log_audit(
                request,
                guild_id,
                "frases.edit",
                detail=f"frase_id={frase_id} frase={frase_text}",
            )
        if update_pack:
            await _log_audit(
                request,
                guild_id,
                "frases.set_pack",
                detail=f"frase_id={frase_id} pack_id={pack_id}",
            )
    return web.json_response({"updated": updated})


# ---------------- API: canales permitidos para frases especiales ----------


@guild_api_manager
async def _api_frase_channels_get(request: web.Request, guild_id: int) -> web.Response:
    guild = _bot_guild(request, guild_id)
    channels = [
        {"id": str(cid), "name": _channel_name(guild, cid)}
        for cid in await list_frase_channels(guild_id)
    ]
    return web.json_response({"channels": channels})


@guild_api_manager
async def _api_frase_channels_post(request: web.Request, guild_id: int) -> web.Response:
    data = await _json_body(request)
    channel_id = _to_int(data.get("channel_id")) if data else None
    if channel_id is None:
        return web.json_response({"error": "channel_id inválido"}, status=400)
    denied = await _reject_gestor_hidden_channel(
        request, _bot_guild(request, guild_id), channel_id
    )
    if denied is not None:
        return denied
    added = await add_frase_channel(guild_id, channel_id)
    if added:
        await _log_audit(
            request, guild_id, "frase_channels.add", detail=f"channel_id={channel_id}"
        )
    return web.json_response({"added": added})


@guild_api_manager
async def _api_frase_channels_delete(
    request: web.Request, guild_id: int
) -> web.Response:
    channel_id = _to_int(request.match_info.get("channel_id"))
    if channel_id is None:
        return web.json_response({"error": "channel_id inválido"}, status=400)
    removed = await remove_frase_channel(guild_id, channel_id)
    if removed:
        await _log_audit(
            request,
            guild_id,
            "frase_channels.remove",
            detail=f"channel_id={channel_id}",
        )
    return web.json_response({"removed": removed})


# ---------------- API: packs de frases especiales --------------------------


@guild_api_manager
async def _api_frase_packs_get(request: web.Request, guild_id: int) -> web.Response:
    packs = await list_frase_packs(guild_id)
    return web.json_response(
        {"packs": packs, "total": len(packs), "limit": frase_pack_limit(guild_id)}
    )


@guild_api_manager
async def _api_frase_packs_post(request: web.Request, guild_id: int) -> web.Response:
    data = await _json_body(request)
    name = (data.get("name") or "").strip() if data else ""
    if not name:
        return web.json_response({"error": "el pack necesita un nombre"}, status=400)
    pack_id = await add_frase_pack(guild_id, name)
    if pack_id is None:
        return web.json_response(
            {"error": "límite de packs alcanzado, o ya existe un pack con ese nombre"},
            status=409,
        )
    await _log_audit(request, guild_id, "frase_packs.create", detail=name)
    return web.json_response({"id": pack_id})


@guild_api_manager
async def _api_frase_packs_delete(request: web.Request, guild_id: int) -> web.Response:
    pack_id = _to_int(request.match_info.get("pack_id"))
    if pack_id is None:
        return web.json_response({"error": "pack_id inválido"}, status=400)
    deleted = await delete_frase_pack(guild_id, pack_id)
    if deleted:
        await _log_audit(
            request, guild_id, "frase_packs.delete", detail=f"pack_id={pack_id}"
        )
    return web.json_response({"deleted": deleted})


@guild_api_manager
async def _api_frase_pack_channels_get(
    request: web.Request, guild_id: int
) -> web.Response:
    pack_id = _to_int(request.match_info.get("pack_id"))
    if pack_id is None:
        return web.json_response({"error": "pack_id inválido"}, status=400)
    guild = _bot_guild(request, guild_id)
    channels = [
        {"id": str(cid), "name": _channel_name(guild, cid)}
        for cid in await list_pack_channels(guild_id, pack_id)
    ]
    return web.json_response({"channels": channels})


@guild_api_manager
async def _api_frase_pack_channels_post(
    request: web.Request, guild_id: int
) -> web.Response:
    pack_id = _to_int(request.match_info.get("pack_id"))
    if pack_id is None:
        return web.json_response({"error": "pack_id inválido"}, status=400)
    data = await _json_body(request)
    channel_id = _to_int(data.get("channel_id")) if data else None
    if channel_id is None:
        return web.json_response({"error": "channel_id inválido"}, status=400)
    denied = await _reject_gestor_hidden_channel(
        request, _bot_guild(request, guild_id), channel_id
    )
    if denied is not None:
        return denied
    ok = await assign_pack_to_channel(guild_id, channel_id, pack_id)
    if not ok:
        return web.json_response({"error": "pack no encontrado"}, status=404)
    await _log_audit(
        request,
        guild_id,
        "frase_packs.assign_channel",
        detail=f"pack_id={pack_id} channel_id={channel_id}",
    )
    return web.json_response({"ok": True})


@guild_api_manager
async def _api_frase_pack_channels_delete(
    request: web.Request, guild_id: int
) -> web.Response:
    pack_id = _to_int(request.match_info.get("pack_id"))
    channel_id = _to_int(request.match_info.get("channel_id"))
    if pack_id is None or channel_id is None:
        return web.json_response({"error": "pack_id o channel_id inválido"}, status=400)
    removed = await unassign_pack_from_channel(guild_id, channel_id, pack_id)
    if removed:
        await _log_audit(
            request,
            guild_id,
            "frase_packs.unassign_channel",
            detail=f"pack_id={pack_id} channel_id={channel_id}",
        )
    return web.json_response({"removed": removed})


# ---------------- API: triggers de canal ------------------------------------


@guild_api_manager
async def _api_triggers_get(request: web.Request, guild_id: int) -> web.Response:
    triggers = await list_guild_triggers(guild_id)
    return web.json_response(
        {
            "triggers": [{**t, "channel_id": str(t["channel_id"])} for t in triggers],
            "total": len(triggers),
            "limit": channel_triggers_limit(guild_id),
            "match_types": list(TRIGGER_MATCH_TYPES),
            "actions": list(TRIGGER_ACTIONS),
        }
    )


@guild_api_manager
async def _api_triggers_post(request: web.Request, guild_id: int) -> web.Response:
    if not _rate_ok(_rate_post, _client_ip(request), 5):
        return web.json_response({"error": "demasiadas solicitudes"}, status=429)
    data = await _json_body(request)
    if data is None:
        return web.json_response({"error": "body inválido"}, status=400)
    channel_id = _to_int(data.get("channel_id"))
    if channel_id is None:
        return web.json_response({"error": "channel_id inválido"}, status=400)
    denied = await _reject_gestor_hidden_channel(
        request, _bot_guild(request, guild_id), channel_id
    )
    if denied is not None:
        return denied
    match_type = data.get("match_type")
    if match_type not in TRIGGER_MATCH_TYPES:
        return web.json_response(
            {"error": f"match_type debe ser uno de: {', '.join(TRIGGER_MATCH_TYPES)}"},
            status=400,
        )
    action = data.get("action")
    if action not in TRIGGER_ACTIONS:
        return web.json_response(
            {"error": f"action debe ser una de: {', '.join(TRIGGER_ACTIONS)}"},
            status=400,
        )
    pattern = (data.get("pattern") or "").strip()
    if not pattern:
        return web.json_response({"error": "pattern vacío"}, status=400)
    # El largo se chequea ANTES de compilar: regex.compile es sincrónico y
    # bloquea el event loop entero (bot incluido) mientras corre -- un patrón
    # de 1 MB tarda ~7 s. El tope es el mismo que aplica add_channel_trigger,
    # así que lo que valida esta ruta es exactamente lo que se guarda.
    if len(pattern) > MAX_TRIGGER_PATTERN:
        return web.json_response(
            {"error": f"pattern supera los {MAX_TRIGGER_PATTERN} caracteres"},
            status=400,
        )
    if match_type == "regex":
        try:
            regex.compile(pattern)
        except regex.error as e:
            return web.json_response({"error": f"regex inválido: {e}"}, status=400)
    pack_id = None
    if data.get("pack_id") is not None:
        pack_id = _to_int(data["pack_id"])
        if pack_id is None:
            return web.json_response({"error": "pack_id inválido"}, status=400)
    trigger_id = await add_channel_trigger(
        guild_id, channel_id, match_type, pattern, action, pack_id=pack_id
    )
    if trigger_id is None:
        return web.json_response(
            {
                "error": "límite de triggers alcanzado, o pattern/match_type/action inválido"
            },
            status=409,
        )
    await _log_audit(
        request,
        guild_id,
        "triggers.create",
        detail=f"channel_id={channel_id} match_type={match_type} action={action}",
    )
    return web.json_response({"id": trigger_id})


@guild_api_manager
async def _api_triggers_delete(request: web.Request, guild_id: int) -> web.Response:
    trigger_id = _to_int(request.match_info.get("trigger_id"))
    if trigger_id is None:
        return web.json_response({"error": "trigger_id inválido"}, status=400)
    deleted = await delete_channel_trigger(guild_id, trigger_id)
    if deleted:
        await _log_audit(
            request, guild_id, "triggers.delete", detail=f"trigger_id={trigger_id}"
        )
    return web.json_response({"deleted": deleted})


# ---------------- API: gifs por guild ----------------


@guild_api_manager
async def _api_server_gifs_get(request: web.Request, guild_id: int) -> web.Response:
    gifs = await list_gif_urls(guild_id)
    # `limit` da el denominador del contador de la pestaña, y `auto_removed_30d`
    # los GIFs que el chequeo de salud sacó solo: sin esto desaparecían sin
    # ningún rastro visible y era indistinguible de un bug.
    senders_by_gif = await list_gif_senders_by_guild(guild_id)
    guild = _bot_guild(request, guild_id)
    for gif in gifs:
        gif["senders"] = [
            {
                **_member_brief(request, guild, s["user_id"]),
                "message_url": _gif_message_url(
                    guild_id, s["channel_id"], s["message_id"]
                ),
                "send_count": s["send_count"],
            }
            for s in senders_by_gif.get(gif["id"], [])
        ]
    return web.json_response(
        {
            "gifs": gifs,
            "total": len(gifs),
            "limit": gifs_limit(guild_id),
            "auto_removed_30d": await count_audit_action(
                guild_id, "gifs.auto_removed", days=30
            ),
        }
    )


@guild_api_manager
async def _api_server_gifs_senders_get(
    request: web.Request, guild_id: int
) -> web.Response:
    """Personas que mandaron al menos un GIF todavía guardado, para el
    selector "por persona" del catálogo."""
    summary = await list_gif_senders_summary(guild_id)
    guild = _bot_guild(request, guild_id)
    senders = [
        {**_member_brief(request, guild, s["user_id"]), "gif_count": s["gif_count"]}
        for s in summary
    ]
    return web.json_response({"senders": senders})


@guild_api_manager
async def _api_server_gifs_by_user_get(
    request: web.Request, guild_id: int
) -> web.Response:
    user_id = _to_int(request.match_info.get("user_id"))
    if user_id is None:
        return web.json_response({"error": "user_id inválido"}, status=400)
    gifs = await list_gifs_by_user(guild_id, user_id)
    for gif in gifs:
        gif["message_url"] = _gif_message_url(
            guild_id, gif.pop("channel_id"), gif.pop("message_id")
        )
    guild = _bot_guild(request, guild_id)
    return web.json_response(
        {
            "user": _member_brief(request, guild, user_id),
            "gifs": gifs,
            "total": len(gifs),
        }
    )


@guild_api_manager
async def _api_server_gifs_post(request: web.Request, guild_id: int) -> web.Response:
    return await _gif_add_impl(request, guild_id)


@guild_api_manager
async def _api_server_gifs_delete(request: web.Request, guild_id: int) -> web.Response:
    return await _gif_delete_impl(
        request, guild_id, request.match_info.get("gif_id", "")
    )


@guild_api_manager
async def _api_server_gifs_block(request: web.Request, guild_id: int) -> web.Response:
    return await _gif_block_impl(
        request, guild_id, request.match_info.get("gif_id", "")
    )


@guild_api_manager
async def _api_server_gifs_blocked_get(
    request: web.Request, guild_id: int
) -> web.Response:
    blocked = await list_blocked_gifs(guild_id)
    return web.json_response({"blocked": blocked, "total": len(blocked)})


@guild_api_manager
async def _api_server_gifs_unblock(request: web.Request, guild_id: int) -> web.Response:
    # key es el content_hash o, para GIFs sin hash (tenor/giphy), la url --
    # lo que haya identificado la fila en list_blocked_gifs (aiohttp ya la
    # decodifica: encodeURIComponent en el frontend, match_info acá).
    if not _rate_ok(_rate_delete, _client_ip(request), 3):
        return web.json_response({"error": "demasiadas solicitudes"}, status=429)
    key = request.match_info.get("key", "")
    if not key:
        return web.json_response({"error": "key inválida"}, status=400)
    deleted = await unblock_gif(guild_id, key) or await unblock_gif(guild_id, None, key)
    if deleted:
        await _log_audit(request, guild_id, "gifs.unblock", detail=key)
    return web.json_response({"unblocked": deleted})


async def _run_gif_health_check_task(guild_id: int, task_id: str) -> None:
    task_manager = get_task_manager()
    try:
        await run_gif_health_check(guild_id, task_id=task_id)
    except Exception:
        log.exception(
            "Fallo en la verificación de GIFs en background (guild=%s)", guild_id
        )
        await task_manager.fail(task_id, error="unknown_error")
    else:
        await task_manager.complete(task_id)


@guild_api_manager
async def _api_server_gifs_verify(request: web.Request, guild_id: int) -> web.Response:
    # Dispara el chequeo en background: con cientos/miles de GIFs y el
    # espaciado entre requests (HEALTH_CHECK_DELAY) esto puede tardar
    # minutos, muy por encima de cualquier timeout razonable de request.
    ip = _client_ip(request)
    if not _rate_ok(_rate_gif_verify, ip, 1, window=300.0):
        return web.json_response({"error": "rate limit"}, status=429)
    total = await count_gif_urls(guild_id)
    task_manager = get_task_manager()
    task = task_manager.create(guild_id=guild_id, type="gif_health_check")
    await task_manager.start(task.id)
    asyncio.create_task(_run_gif_health_check_task(guild_id, task.id))
    return web.json_response(
        {"started": True, "total": total, "checking": min(total, HEALTH_CHECK_BATCH)}
    )


# ---------------- API: Tasks (TaskManager, Fase 4) ----------------
#
# Solo lectura: el Dashboard hace polling condicional de esto mientras haya
# alguna Task running para el guild (ver landing/js/tabs/gifs.js). error ya
# viene sanitizado por TaskManager.fail() (Fase 1) -- nunca es un traceback,
# así que exponerlo tal cual es seguro.


def _task_json(task) -> dict:
    return {
        "id": task.id,
        "type": task.type,
        "status": task.status,
        "started_at": task.started_at.isoformat() if task.started_at else None,
        "finished_at": task.finished_at.isoformat() if task.finished_at else None,
        "progress_current": task.progress_current,
        "progress_total": task.progress_total,
        "message": task.message,
        "error": task.error,
    }


@guild_api
async def _api_server_tasks_get(request: web.Request, guild_id: int) -> web.Response:
    tasks = get_task_manager().list_for_guild(guild_id)
    return web.json_response({"tasks": [_task_json(t) for t in tasks]})


# ---------------- API: YouTube (suscripciones, tab del dashboard) ----------------

# Paridad con la categoría YouTube de /settings (cogs/settings.py ->
# YouTubeCategory): agregar, quitar, mención por rol y el aviso de
# last_error del fix de cogs/youtube.py._check_one.


def _youtube_sub_json(guild, s: dict) -> dict:
    return {
        "id": s["id"],
        "youtube_channel_id": s["youtube_channel_id"],
        "youtube_channel_name": s["youtube_channel_name"],
        "discord_channel_id": str(s["discord_channel_id"]),
        "discord_channel_name": _channel_name(guild, s["discord_channel_id"]),
        "mention_role_id": str(s["mention_role_id"]) if s["mention_role_id"] else None,
        "last_error": s["last_error"],
    }


@guild_api_manager
async def _api_youtube_get(request: web.Request, guild_id: int) -> web.Response:
    guild = _bot_guild(request, guild_id)
    subs = await list_youtube_subs(guild_id)
    return web.json_response(
        {"subscriptions": [_youtube_sub_json(guild, s) for s in subs]}
    )


@guild_api_manager
async def _api_youtube_post(request: web.Request, guild_id: int) -> web.Response:
    ip = _client_ip(request)
    if not _rate_ok(_rate_post, ip, 5):
        return web.json_response({"error": "rate limit"}, status=429)
    data = await _json_body(request)
    channel_id = (data.get("channel_id") or "").strip() if data else ""
    discord_channel_id = _to_int(data.get("discord_channel_id")) if data else None
    if not channel_id or discord_channel_id is None:
        return web.json_response(
            {"error": "channel_id y discord_channel_id son obligatorios"}, status=400
        )
    denied = await _reject_gestor_hidden_channel(
        request, _bot_guild(request, guild_id), discord_channel_id
    )
    if denied is not None:
        return denied
    resolved = await resolve_youtube_channel(channel_id)
    if resolved is None:
        return web.json_response(
            {"error": "No se pudo obtener información del canal. Verifica el ID."},
            status=400,
        )
    channel_id = resolved.get("id") or channel_id
    channel_name = resolved["name"] or channel_id
    added = await add_youtube_sub(
        guild_id, discord_channel_id, channel_id, channel_name, discord_channel_id
    )
    if added:
        if resolved["latest_video_id"]:
            await update_last_video_id(
                guild_id, channel_id, resolved["latest_video_id"]
            )
        await _log_audit(request, guild_id, "youtube.add", detail=channel_name)
    return web.json_response({"added": added})


@guild_api_manager
async def _api_youtube_delete(request: web.Request, guild_id: int) -> web.Response:
    ip = _client_ip(request)
    if not _rate_ok(_rate_delete, ip, 3):
        return web.json_response({"error": "rate limit"}, status=429)
    sub_id = _to_int(request.match_info.get("sub_id"))
    if sub_id is None:
        return web.json_response({"error": "id inválido"}, status=400)
    removed = await remove_youtube_sub_by_id(guild_id, sub_id)
    if removed:
        await _log_audit(request, guild_id, "youtube.remove", detail=f"sub_id={sub_id}")
    return web.json_response({"removed": removed})


@guild_api_manager
async def _api_youtube_patch(request: web.Request, guild_id: int) -> web.Response:
    sub_id = _to_int(request.match_info.get("sub_id"))
    if sub_id is None:
        return web.json_response({"error": "id inválido"}, status=400)
    data = await _json_body(request)
    if data is None or "mention_role_id" not in data:
        return web.json_response(
            {"error": "mention_role_id es obligatorio"}, status=400
        )
    role_id = None
    if data["mention_role_id"] is not None:
        role_id = _to_int(data["mention_role_id"])
        if role_id is None:
            return web.json_response({"error": "mention_role_id inválido"}, status=400)
    updated = await set_youtube_mention_role_by_id(guild_id, sub_id, role_id)
    if updated:
        await _log_audit(
            request,
            guild_id,
            "youtube.update_mention_role",
            detail=f"sub_id={sub_id} role_id={role_id}",
        )
    return web.json_response({"updated": updated})


# ---------------- API: Twitch (suscripciones, tab del dashboard) ----------------

# Paridad con la categoría Twitch de /settings (cogs/settings.py ->
# TwitchCategory) y con la API de YouTube de arriba -- misma forma, mismo
# estilo de aviso de last_error. Único agregado real: TWITCH_NOT_CONFIGURED,
# porque a diferencia de YouTube esta integración depende de credenciales
# opcionales (TWITCH_CLIENT_ID/TWITCH_CLIENT_SECRET) que el bot puede no
# tener -- sin eso, "no se pudo resolver el canal" sería un mensaje confuso
# (sugiere revisar el nombre cuando el problema es de configuración del bot).


def _twitch_sub_json(guild, s: dict) -> dict:
    return {
        "id": s["id"],
        "twitch_user_id": s["twitch_user_id"],
        "twitch_login": s["twitch_login"],
        "discord_channel_id": str(s["discord_channel_id"]),
        "discord_channel_name": _channel_name(guild, s["discord_channel_id"]),
        "mention_role_id": str(s["mention_role_id"]) if s["mention_role_id"] else None,
        "last_error": s["last_error"],
    }


@guild_api_manager
async def _api_twitch_get(request: web.Request, guild_id: int) -> web.Response:
    guild = _bot_guild(request, guild_id)
    subs = await list_twitch_subs(guild_id)
    return web.json_response(
        {
            "configured": twitch_is_configured(),
            "subscriptions": [_twitch_sub_json(guild, s) for s in subs],
        }
    )


@guild_api_manager
async def _api_twitch_post(request: web.Request, guild_id: int) -> web.Response:
    if not twitch_is_configured():
        return web.json_response(
            {"error": "Purgito no tiene configurada la integración con Twitch"},
            status=503,
        )
    ip = _client_ip(request)
    if not _rate_ok(_rate_post, ip, 5):
        return web.json_response({"error": "rate limit"}, status=429)
    data = await _json_body(request)
    channel_login = (data.get("channel_login") or "").strip() if data else ""
    discord_channel_id = _to_int(data.get("discord_channel_id")) if data else None
    if not channel_login or discord_channel_id is None:
        return web.json_response(
            {"error": "channel_login y discord_channel_id son obligatorios"},
            status=400,
        )
    denied = await _reject_gestor_hidden_channel(
        request, _bot_guild(request, guild_id), discord_channel_id
    )
    if denied is not None:
        return denied
    try:
        resolved = await resolve_twitch_channel(channel_login)
    except TwitchNotConfigured:
        return web.json_response(
            {"error": "Purgito no tiene configurada la integración con Twitch"},
            status=503,
        )
    if resolved is None:
        return web.json_response(
            {"error": "No se pudo obtener información del canal. Verifica el nombre."},
            status=400,
        )
    added = await add_twitch_sub(
        guild_id, resolved["id"], resolved["login"], discord_channel_id
    )
    if added:
        await _log_audit(request, guild_id, "twitch.add", detail=resolved["login"])
    return web.json_response({"added": added})


@guild_api_manager
async def _api_twitch_delete(request: web.Request, guild_id: int) -> web.Response:
    ip = _client_ip(request)
    if not _rate_ok(_rate_delete, ip, 3):
        return web.json_response({"error": "rate limit"}, status=429)
    sub_id = _to_int(request.match_info.get("sub_id"))
    if sub_id is None:
        return web.json_response({"error": "id inválido"}, status=400)
    removed = await remove_twitch_sub_by_id(guild_id, sub_id)
    if removed:
        await _log_audit(request, guild_id, "twitch.remove", detail=f"sub_id={sub_id}")
    return web.json_response({"removed": removed})


@guild_api_manager
async def _api_twitch_patch(request: web.Request, guild_id: int) -> web.Response:
    sub_id = _to_int(request.match_info.get("sub_id"))
    if sub_id is None:
        return web.json_response({"error": "id inválido"}, status=400)
    data = await _json_body(request)
    if data is None or "mention_role_id" not in data:
        return web.json_response(
            {"error": "mention_role_id es obligatorio"}, status=400
        )
    role_id = None
    if data["mention_role_id"] is not None:
        role_id = _to_int(data["mention_role_id"])
        if role_id is None:
            return web.json_response({"error": "mention_role_id inválido"}, status=400)
    updated = await set_twitch_mention_role_by_id(guild_id, sub_id, role_id)
    if updated:
        await _log_audit(
            request,
            guild_id,
            "twitch.update_mention_role",
            detail=f"sub_id={sub_id} role_id={role_id}",
        )
    return web.json_response({"updated": updated})


# ---------------- API: RSS / Feeds ----------------


def _rss_sub_json(guild, s: dict) -> dict:
    return {
        "id": s["id"],
        "feed_url": s["feed_url"],
        "feed_title": s["feed_title"],
        "discord_channel_id": str(s["discord_channel_id"]),
        "discord_channel_name": _channel_name(guild, s["discord_channel_id"]),
        "mention_role_id": str(s["mention_role_id"]) if s["mention_role_id"] else None,
        "last_error": s["last_error"],
    }


@guild_api_manager
async def _api_rss_get(request: web.Request, guild_id: int) -> web.Response:
    guild = _bot_guild(request, guild_id)
    subs = await list_rss_subs(guild_id)
    return web.json_response({"subscriptions": [_rss_sub_json(guild, s) for s in subs]})


@guild_api_manager
async def _api_rss_post(request: web.Request, guild_id: int) -> web.Response:
    ip = _client_ip(request)
    if not _rate_ok(_rate_post, ip, 5):
        return web.json_response({"error": "rate limit"}, status=429)
    data = await _json_body(request)
    feed_url = (data.get("feed_url") or "").strip() if data else ""
    discord_channel_id = _to_int(data.get("discord_channel_id")) if data else None
    if not feed_url or discord_channel_id is None:
        return web.json_response(
            {"error": "feed_url y discord_channel_id son obligatorios"}, status=400
        )
    denied = await _reject_gestor_hidden_channel(
        request, _bot_guild(request, guild_id), discord_channel_id
    )
    if denied is not None:
        return denied
    resolved = await resolve_rss_feed(feed_url)
    if resolved is None:
        return web.json_response(
            {"error": "No se pudo obtener información del feed. Verifica la URL."},
            status=400,
        )
    feed_title = resolved["title"] or feed_url
    added = await add_rss_sub(guild_id, feed_url, feed_title, discord_channel_id)
    if added:
        if resolved["latest_item_id"]:
            await update_last_item_id(guild_id, feed_url, resolved["latest_item_id"])
        await _log_audit(request, guild_id, "rss.add", detail=feed_title)
    return web.json_response({"added": added})


@guild_api_manager
async def _api_rss_delete(request: web.Request, guild_id: int) -> web.Response:
    ip = _client_ip(request)
    if not _rate_ok(_rate_delete, ip, 3):
        return web.json_response({"error": "rate limit"}, status=429)
    sub_id = _to_int(request.match_info.get("sub_id"))
    if sub_id is None:
        return web.json_response({"error": "id inválido"}, status=400)
    removed = await remove_rss_sub_by_id(guild_id, sub_id)
    if removed:
        await _log_audit(request, guild_id, "rss.remove", detail=f"sub_id={sub_id}")
    return web.json_response({"removed": removed})


@guild_api_manager
async def _api_rss_patch(request: web.Request, guild_id: int) -> web.Response:
    sub_id = _to_int(request.match_info.get("sub_id"))
    if sub_id is None:
        return web.json_response({"error": "id inválido"}, status=400)
    data = await _json_body(request)
    if data is None or "mention_role_id" not in data:
        return web.json_response(
            {"error": "mention_role_id es obligatorio"}, status=400
        )
    role_id = None
    if data["mention_role_id"] is not None:
        role_id = _to_int(data["mention_role_id"])
        if role_id is None:
            return web.json_response({"error": "mention_role_id inválido"}, status=400)
    updated = await set_rss_mention_role_by_id(guild_id, sub_id, role_id)
    if updated:
        await _log_audit(
            request,
            guild_id,
            "rss.update_mention_role",
            detail=f"sub_id={sub_id} role_id={role_id}",
        )
    return web.json_response({"updated": updated})


# ---------------- API: embeds (editor del panel) ----------------

# Límites reales de Discord para embeds (title/description/fields/etc.).
_EMBED_MAX_TITLE = 256
_EMBED_MAX_DESCRIPTION = 4096
_EMBED_MAX_FIELDS = 25
_EMBED_MAX_FIELD_NAME = 256
_EMBED_MAX_FIELD_VALUE = 1024
_EMBED_MAX_FOOTER = 2048
_EMBED_MAX_AUTHOR = 256
_EMBED_MAX_TOTAL = 6000
_EMBED_MAX_COUNT = 10  # Discord: máximo de embeds por mensaje en modo clásico.


def embed_char_count(embed: dict) -> int:
    """Caracteres que Discord cuenta contra el límite de 6000 por mensaje:
    title + description + footer.text + author.name + fields (name y value).
    Espejo de embedChars() en panel.js — mantener en sync."""
    fields = embed.get("fields") or []
    return (
        len(embed.get("title") or "")
        + len(embed.get("description") or "")
        + len((embed.get("footer") or {}).get("text") or "")
        + len((embed.get("author") or {}).get("name") or "")
        + sum(
            len(f.get("name") or "") + len(f.get("value") or "")
            for f in fields
            if isinstance(f, dict)
        )
    )


def validate_embed_payload(embed: dict) -> str | None:
    """Valida un dict de embed contra los límites reales de Discord.

    Devuelve un mensaje de error o None si es válido. Efecto lateral
    deliberado: si `color` viene como string hex ("#8B6EF5"), lo convierte a
    int in place — discord.Embed.from_dict espera un int, no un hex con #.
    """
    if not isinstance(embed, dict):
        return "embed inválido: se esperaba un objeto"

    title = embed.get("title") or ""
    description = embed.get("description") or ""
    fields = embed.get("fields") or []
    footer_text = (embed.get("footer") or {}).get("text") or ""
    author_name = (embed.get("author") or {}).get("name") or ""

    if not isinstance(title, str) or not isinstance(description, str):
        return "title y description deben ser texto"
    if len(title) > _EMBED_MAX_TITLE:
        return f"title supera los {_EMBED_MAX_TITLE} caracteres"
    if len(description) > _EMBED_MAX_DESCRIPTION:
        return f"description supera los {_EMBED_MAX_DESCRIPTION} caracteres"
    if not isinstance(fields, list) or len(fields) > _EMBED_MAX_FIELDS:
        return f"fields admite máximo {_EMBED_MAX_FIELDS} elementos"
    if len(footer_text) > _EMBED_MAX_FOOTER:
        return f"footer.text supera los {_EMBED_MAX_FOOTER} caracteres"
    if len(author_name) > _EMBED_MAX_AUTHOR:
        return f"author.name supera los {_EMBED_MAX_AUTHOR} caracteres"

    for i, f in enumerate(fields):
        if not isinstance(f, dict):
            return f"field {i + 1} inválido"
        name = f.get("name") or ""
        value = f.get("value") or ""
        if not isinstance(name, str) or not isinstance(value, str):
            return f"field {i + 1}: name y value deben ser texto"
        if not name.strip() or not value.strip():
            return f"field {i + 1}: name y value no pueden estar vacíos"
        if len(name) > _EMBED_MAX_FIELD_NAME:
            return f"field {i + 1}: name supera los {_EMBED_MAX_FIELD_NAME} caracteres"
        if len(value) > _EMBED_MAX_FIELD_VALUE:
            return (
                f"field {i + 1}: value supera los {_EMBED_MAX_FIELD_VALUE} caracteres"
            )
    if embed_char_count(embed) > _EMBED_MAX_TOTAL:
        return f"el embed supera los {_EMBED_MAX_TOTAL} caracteres en total"

    # Discord rechaza embeds sin contenido visible.
    if not any(
        (
            title.strip(),
            description.strip(),
            fields,
            footer_text.strip(),
            author_name.strip(),
            embed.get("image"),
            embed.get("thumbnail"),
        )
    ):
        return "el embed está vacío: completa al menos un campo"

    color = embed.get("color")
    if isinstance(color, str):
        try:
            color = int(color.lstrip("#"), 16)
        except ValueError:
            return "color inválido: usa formato #RRGGBB"
        embed["color"] = color
    if color is not None and not (isinstance(color, int) and 0 <= color <= 0xFFFFFF):
        return "color inválido: fuera de rango"

    timestamp = embed.get("timestamp")
    if timestamp is not None:
        if not isinstance(timestamp, str):
            return "timestamp inválido"
        try:
            datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
        except ValueError:
            return "timestamp inválido"
    return None


def validate_embeds_payload(embeds) -> str | None:
    """Valida una lista de hasta 10 embeds (modo clásico). Cada embed se valida
    con validate_embed_payload, y además el tope de 6000 caracteres aplica a la
    SUMA de todos los embeds del mensaje (regla real de Discord, no por embed).
    Convierte los colores hex a int in place (efecto lateral heredado de
    validate_embed_payload)."""
    if not isinstance(embeds, list) or not embeds:
        return "se esperaba una lista de al menos un embed"
    if len(embeds) > _EMBED_MAX_COUNT:
        return f"máximo {_EMBED_MAX_COUNT} embeds por mensaje"
    for i, embed in enumerate(embeds):
        err = validate_embed_payload(embed)
        if err:
            return f"Embed {i + 1}: {err}"
    total = sum(embed_char_count(e) for e in embeds)
    if total > _EMBED_MAX_TOTAL:
        return (
            f"el mensaje supera los {_EMBED_MAX_TOTAL} caracteres "
            f"sumando todos los embeds ({total})"
        )
    return None


def validate_buttons_payload(buttons: Any) -> str | None:
    """Valida la lista de botones de un mensaje o plantilla composite (hasta 5 botones por fila)."""
    if not isinstance(buttons, list):
        return "la lista de botones debe ser un arreglo"
    if len(buttons) > 5:
        return "un mensaje no puede tener más de 5 botones por fila"
    for i, b in enumerate(buttons):
        if not isinstance(b, dict):
            return f"Botón {i + 1}: estructura inválida"
        label = str(b.get("label") or "").strip()
        if not label:
            return f"Botón {i + 1}: la etiqueta no puede estar vacía"
        if len(label) > 80:
            return f"Botón {i + 1}: la etiqueta no puede superar los 80 caracteres"
        b_style = b.get("style", "link")
        if b_style not in ("link", "role", "modal"):
            return f"Botón {i + 1}: estilo '{b_style}' no soportado"
        if b_style == "link":
            url = str(b.get("url") or "").strip()
            if not url:
                return f"Botón {i + 1}: los botones de enlace necesitan una URL"
            if not _is_valid_http_url(url) and not ("{" in url and "}" in url):
                return f"Botón {i + 1}: la URL debe comenzar con http:// o https://"
        elif b_style == "role":
            role_id = _to_int(b.get("role_id"))
            if not role_id:
                return f"Botón {i + 1}: los botones de rol necesitan un rol asignado"
        elif b_style == "modal":
            modal_title = str(
                b.get("modal_title")
                if b.get("modal_title") is not None
                else b.get("title", "")
            ).strip()
            if not modal_title:
                return f"Botón {i + 1}: los botones de modal necesitan un título"
            if len(modal_title) > 45:
                return f"Botón {i + 1}: el título del modal supera los 45 caracteres"
            fields = (
                b.get("modal_fields")
                if b.get("modal_fields") is not None
                else b.get("fields")
            )
            if fields is not None:
                if not isinstance(fields, list) or not (1 <= len(fields) <= 5):
                    return f"Botón {i + 1}: un modal debe tener entre 1 y 5 campos"
                for fi, f in enumerate(fields):
                    if not isinstance(f, dict):
                        return f"Botón {i + 1}, Campo {fi + 1}: estructura inválida"
                    flabel = str(f.get("label") or "").strip()
                    if not flabel:
                        return f"Botón {i + 1}, Campo {fi + 1}: la etiqueta no puede estar vacía"
                    if len(flabel) > 45:
                        return f"Botón {i + 1}, Campo {fi + 1}: la etiqueta no puede superar los 45 caracteres"
                    fstyle = f.get("style", "short")
                    if fstyle not in ("short", "paragraph"):
                        return f"Botón {i + 1}, Campo {fi + 1}: estilo inválido (usa 'short' o 'paragraph')"
                    if f.get("placeholder") and len(str(f.get("placeholder"))) > 100:
                        return f"Botón {i + 1}, Campo {fi + 1}: el placeholder no puede superar los 100 caracteres"
            dest = b.get("destination")
            if dest is not None:
                if not isinstance(dest, dict):
                    return f"Botón {i + 1}: el destino del modal es inválido"
                dtype = dest.get("type", "dm_confirmation")
                if dtype not in ("channel", "dm_confirmation"):
                    return f"Botón {i + 1}: tipo de destino de modal no soportado"
                if dtype == "channel":
                    cid = dest.get("channel_id")
                    if cid is None or not (
                        isinstance(cid, int)
                        or (isinstance(cid, str) and cid.strip().isdigit())
                    ):
                        return f"Botón {i + 1}: el destino de tipo canal necesita un canal válido"
    return None


def _extract_embeds(data: dict) -> tuple[list, str | None]:
    """Saca la lista de embeds del body y la valida. Acepta el formato nuevo
    ({"embeds": [...]}); no hay clientes con el formato viejo de {"embed": {...}}
    porque el panel es el único consumidor y ya manda arrays."""
    embeds = data.get("embeds")
    err = validate_embeds_payload(embeds)
    return (embeds or []), err


def _block_text(b: dict) -> str:
    kind = b.get("type")
    if kind == "text":
        return (b.get("content") or "").strip()
    if kind == "section":
        for tx in b.get("texts", []) or []:
            if isinstance(tx, str) and tx.strip():
                return tx.strip()
    if kind == "container":
        for c in b.get("children", []) or []:
            s = _block_text(c)
            if s:
                return s
    return ""


def _layout_preview(layout: dict) -> str:
    """Texto legible del primer bloque con contenido, para el listado de
    /settings en Discord (donde `message` no puede ser NULL)."""
    for b in layout.get("blocks", []) or []:
        s = _block_text(b)
        if s:
            return s[:60]
    return "[layout]"


def _extract_content(data: dict) -> tuple[str, str, str, str | None]:
    """Valida el contenido del body según content_mode y devuelve
    (content_mode, json_a_guardar, preview_legible, error).

    - 'layout_v2': valida contra validate_layout_v2_payload, guarda el layout.
    - 'classic_embed' (default): valida el array de embeds, guarda la lista.
    Los dos formatos comparten la columna embed_json; content_mode desambigua.

    Si el body trae send_options (envío silencioso / restricción de menciones,
    Fase 5.6), se guardan dentro del mismo JSON: como clave extra del dict del
    layout, o envolviendo la lista de embeds en {"embeds": [...],
    "send_options": {...}} — normalize_embeds_json ya conoce ese wrapper."""
    mode = data.get("content_mode") or "classic_embed"
    options = sanitize_send_options(data.get("send_options"))
    opts_err = validate_send_options(options)
    if opts_err:
        return "", "", "", opts_err
    if mode == "layout_v2":
        layout = data.get("layout")
        err = validate_layout_v2_payload(layout)
        if err:
            return "", "", "", err
        # Los bloques de archivo referencian bytes en memoria de proceso con
        # TTL corto (ver _pending_layout_files) — nada que sobreviva hasta el
        # próximo disparo de un anuncio programado ni hasta que se cargue una
        # plantilla guardada. Esta función es el punto único que usan
        # /embeds/schedule y /embeds/templates (POST y PUT), así que el
        # rechazo acá cubre los tres.
        if has_file_block(layout.get("blocks")):
            return (
                "",
                "",
                "",
                "los bloques de archivo no se pueden programar ni guardar en una"
                ' plantilla — solo funcionan con "Enviar ahora"',
            )
        if options:
            layout["send_options"] = options
        return mode, json.dumps(layout), _layout_preview(layout), None
    embeds, err = _extract_embeds(data)
    if err:
        return "", "", "", err
    preview = (embeds[0].get("title") or "").strip()[:60] or "[embed]"
    payload = {"embeds": embeds, "send_options": options} if options else embeds
    return "classic_embed", json.dumps(payload), preview, None


async def _register_role_buttons(bot, guild_id: int, assignments: list[dict]) -> None:
    """Persiste el mapeo custom_id -> acción (layout_button_actions) y registra
    los botones nuevos como vista persistente EN VIVO, para que funcionen sin
    esperar el próximo reinicio del bot. `assignments` sale de
    layout_v2.assign_button_custom_ids (vacío si el layout no tiene botones
    interactivos nuevos, en cuyo caso esto no hace nada)."""
    if not assignments:
        return
    from cogs.layout_buttons import register_button_actions

    rows = []
    for a in assignments:
        action_type = a.get("action_type", "role_toggle")
        if action_type == "role_toggle":
            action_data = json.dumps({"role_id": a["role_id"]})
        elif action_type == "open_modal":
            action_data = json.dumps(
                {
                    "title": a.get("modal_title", "Formulario"),
                    "fields": a.get("modal_fields", []),
                    "destination": a.get("destination") or {"type": "dm_confirmation"},
                    "response_message": a.get("response_message", ""),
                }
            )
        else:
            continue
        await add_button_action(a["custom_id"], guild_id, action_type, action_data)
        rows.append(
            {
                "custom_id": a["custom_id"],
                "guild_id": guild_id,
                "action_type": action_type,
                "action_data": action_data,
            }
        )
    await register_button_actions(bot, rows)


async def _reject_unassignable_roles(request: web.Request, guild_id: int, layout):
    """Respuesta de error si algún botón de rol del layout apunta a un rol que
    no corresponde, o None si están todos bien.

    validate_layout_v2_payload solo mira que role_id sea un número: sin esto,
    el id podía ser de CUALQUIER rol (mismo IDOR por id numérico que pack_id).
    Dos cosas distintas se cierran acá:

    - Rol de otro servidor: el click ya fallaba (guild.get_role resuelve contra
      el guild de la interacción), pero quedaba un botón muerto guardado en
      layout_button_actions. Se rechaza al crearlo, no al clickearlo.
    - Escalada de privilegios: el panel se entra con MANAGE_GUILD, que NO
      incluye gestionar roles. Sin este chequeo, quien tuviera acceso al panel
      podía fabricarse un botón que reparte cualquier rol por debajo del bot
      -- Administrador incluido -- y clickearlo. Se aplica la misma jerarquía
      que Discord aplica en su propia UI: nada por encima del top role de uno
      mismo (el dueño del servidor no tiene ese techo).
    """
    role_ids = [
        btn.get("role_id")
        for btn in iter_buttons(layout.get("blocks") or [])
        if btn.get("style") == "role"
    ]
    if not role_ids:
        return None
    guild = _bot_guild(request, guild_id)
    session = await get_session(request)
    member = guild.get_member(int(session["user_id"]))
    for raw in role_ids:
        role = guild.get_role(int(raw))
        if role is None or role.is_default():
            return web.json_response(
                {
                    "error": "un botón de rol apunta a un rol que no existe en este servidor"
                },
                status=400,
            )
        if role.managed:
            return web.json_response(
                {
                    "error": f"el rol {role.name} lo gestiona una integración y no se puede repartir"
                },
                status=400,
            )
        if guild.me is None or role >= guild.me.top_role:
            return web.json_response(
                {
                    "error": f"el rol {role.name} está por encima del rol de Purgito: el botón no podría asignarlo"
                },
                status=400,
            )
        # member None = no está cacheado; se trata como el caso restrictivo.
        if guild.owner_id != getattr(member, "id", None) and (
            member is None or role >= member.top_role
        ):
            return web.json_response(
                {
                    "error": f"no puedes repartir el rol {role.name}: está por encima del tuyo"
                },
                status=403,
            )
    return None


async def _resolve_target_channel(
    request: web.Request,
    guild_id: int,
    channel_id: int | None,
    require_embeds: bool = False,
):
    """Resuelve un canal en el guild con soporte para caché, threads y fallback de Discord API.

    Retorna (canal, None) si es válido y con permisos adecuados, o (None, web.json_response).
    """
    if channel_id is None:
        return None, web.json_response({"error": "channel_id inválido"}, status=400)
    guild = _bot_guild(request, guild_id)
    channel = guild.get_channel(channel_id) if guild else None
    if not isinstance(
        channel,
        (
            discord.TextChannel,
            discord.VoiceChannel,
            discord.StageChannel,
            discord.Thread,
        ),
    ):
        channel = None

    if channel is None and guild and hasattr(guild, "get_thread"):
        th = guild.get_thread(channel_id)
        if isinstance(th, discord.Thread):
            channel = th

    if channel is None:
        bot = request.app.get("bot")
        if bot and hasattr(bot, "fetch_channel"):
            try:
                fetched = await bot.fetch_channel(channel_id)
                if isinstance(
                    fetched,
                    (
                        discord.TextChannel,
                        discord.VoiceChannel,
                        discord.StageChannel,
                        discord.Thread,
                    ),
                ):
                    ch_guild = getattr(fetched, "guild", None)
                    if ch_guild and getattr(ch_guild, "id", None) == guild_id:
                        channel = fetched
            except Exception:
                channel = None

    if not channel:
        return None, web.json_response(
            {"error": "el canal no existe en este servidor"}, status=400
        )
    if guild is not None:
        # Mismo motivo que el filtro de _api_channels: un Gestor no tiene por
        # qué poder ver todo lo que el bot ve, así que no puede mandarle un
        # embed/anuncio a un canal que él mismo no puede abrir en Discord,
        # aunque conozca su ID (p.ej. porque quedó en un link viejo).
        visible = await _gestor_channel_visibility(request, guild)
        if visible is not None and not visible(channel):
            return None, web.json_response(
                {"error": "el canal no existe en este servidor"}, status=400
            )
    me = (guild.me if guild else None) or (
        guild.get_member(request.app["bot"].user.id)
        if guild and request.app.get("bot") and request.app["bot"].user
        else None
    )
    if me and hasattr(channel, "permissions_for"):
        perms = channel.permissions_for(me)
        if not perms.send_messages or (require_embeds and not perms.embed_links):
            err_msg = (
                "el bot no tiene permiso de enviar mensajes/embeds en ese canal"
                if require_embeds
                else "el bot no tiene permiso de enviar mensajes en ese canal"
            )
            return None, web.json_response({"error": err_msg}, status=403)
    return channel, None


async def _embed_target_channel(
    request: web.Request, guild_id: int, channel_id: int | None
):
    """(canal, None) si el canal es del guild y el bot puede mandar embeds ahí;
    si no, (None, respuesta de error)."""
    return await _resolve_target_channel(
        request, guild_id, channel_id, require_embeds=True
    )


@guild_api_manager
async def _api_embeds_send(request: web.Request, guild_id: int) -> web.Response:
    ip = _client_ip(request)
    if not _rate_ok(_rate_post, ip, 5):
        return web.json_response({"error": "rate limit"}, status=429)
    data = await _json_body(request)
    if data is None:
        return web.json_response({"error": "body inválido"}, status=400)
    mode = data.get("content_mode") or "classic_embed"
    if mode == "layout_v2":
        err = validate_layout_v2_payload(data.get("layout"))
    else:
        _, err = _extract_embeds(data)
    if err:
        return web.json_response({"error": err}, status=400)
    channel, denied = await _embed_target_channel(
        request, guild_id, _to_int(data.get("channel_id"))
    )
    if denied is not None:
        return denied
    send_options = sanitize_send_options(data.get("send_options"))
    opts_err = validate_send_options(send_options)
    if opts_err:
        return web.json_response({"error": opts_err}, status=400)
    extra = send_kwargs(send_options)
    custom_identity = wants_custom_identity(send_options)
    discord_files: list[discord.File] = []
    used_upload_ids: list[str] = []
    if mode == "layout_v2":
        denied = await _reject_unassignable_roles(request, guild_id, data["layout"])
        if denied is not None:
            return denied
        discord_files, used_upload_ids, file_err = _resolve_layout_files(
            data["layout"].get("blocks"), guild_id
        )
        if file_err:
            return web.json_response({"error": file_err}, status=400)
    try:
        if mode == "layout_v2":
            layout = data["layout"]
            assignments = assign_button_custom_ids(layout)
            await _register_role_buttons(request.app["bot"], guild_id, assignments)
            view = build_layout_view(layout, files=discord_files)
            # files solo se agrega al kwargs cuando hay algo -- ni channel.send
            # ni (sobre todo) Webhook.send toleran files=None: channel.send lo
            # traduce a MISSING solo, Webhook.send lo pasa crudo y explota
            # iterándolo (ver handle_message_parameters en discord/http.py).
            content_kwargs: dict = {"view": view, **extra}
            if discord_files:
                content_kwargs["files"] = discord_files
            if custom_identity:
                await send_via_webhook(
                    request.app["bot"],
                    guild_id,
                    channel,
                    username=send_options.get("username", ""),
                    avatar_url=send_options.get("avatar_url", ""),
                    **content_kwargs,
                )
            else:
                await channel.send(**content_kwargs)
        else:
            embeds = [discord.Embed.from_dict(e) for e in data["embeds"]]
            if custom_identity:
                await send_via_webhook(
                    request.app["bot"],
                    guild_id,
                    channel,
                    username=send_options.get("username", ""),
                    avatar_url=send_options.get("avatar_url", ""),
                    embeds=embeds,
                    **extra,
                )
            else:
                await channel.send(embeds=embeds, **extra)
    except WebhookIdentityError as e:
        return web.json_response({"error": str(e)}, status=400)
    except discord.HTTPException as e:
        # Típicamente una URL de imagen/ícono que Discord rechaza.
        return web.json_response(
            {"error": f"Discord rechazó el contenido: {e.text or e}"}, status=400
        )
    # Recién acá, con el envío confirmado: si hubiera fallado (permisos,
    # Discord rechazando el contenido) los archivos pendientes quedan vivos
    # para el reintento, en vez de obligar a resubirlos.
    for upload_id in used_upload_ids:
        _pending_layout_files.pop(upload_id, None)
    await _log_audit(
        request, guild_id, "embeds.send", detail=f"channel_id={channel.id}"
    )
    return web.json_response({"sent": True})


def _parse_announcement_schedule(
    data: dict,
) -> tuple[str, int | None, int | None, int | None, list[int] | None] | web.Response:
    """Valida mode/interval_minutes/hour/minute/weekdays de un anuncio
    programado: (mode, interval_minutes, hour, minute, weekdays) o una
    respuesta de error. Compartido entre los tres lugares que crean o
    actualizan un anuncio (embed, texto plano, PUT) -- antes esta
    validación estaba triplicada, cada copia con su propio riesgo de
    divergir silenciosamente de las otras dos.

    weekly reusa exactamente la validación de hour/minute de daily y le
    suma weekdays: lista no vacía de enteros 0-6 (lunes=0, mismo criterio
    que datetime.weekday())."""
    mode = data.get("mode")
    interval_minutes = hour = minute = None
    weekdays = None
    if mode == "interval":
        interval_minutes = _to_int(data.get("interval_minutes"))
        # Mismo rango que la UI de anuncios de /settings (5-1440 minutos).
        if interval_minutes is None or not (5 <= interval_minutes <= 1440):
            return web.json_response(
                {"error": "interval_minutes debe estar entre 5 y 1440"}, status=400
            )
    elif mode in ("daily", "weekly"):
        hour = _to_int(data.get("hour"))
        minute = _to_int(data.get("minute"))
        if (
            hour is None
            or minute is None
            or not (0 <= hour <= 23 and 0 <= minute <= 59)
        ):
            return web.json_response(
                {"error": "hora inválida (HH 0-23, MM 0-59)"}, status=400
            )
        if mode == "weekly":
            raw_weekdays = data.get("weekdays")
            if not isinstance(raw_weekdays, list) or not raw_weekdays:
                return web.json_response(
                    {"error": "elige al menos un día de la semana"}, status=400
                )
            parsed_weekdays = [_to_int(d) for d in raw_weekdays]
            if any(d is None or not (0 <= d <= 6) for d in parsed_weekdays):
                return web.json_response(
                    {"error": "weekdays debe ser una lista de números 0-6 (lunes=0)"},
                    status=400,
                )
            weekdays = parsed_weekdays
    else:
        return web.json_response(
            {"error": "mode debe ser 'interval', 'daily' o 'weekly'"}, status=400
        )
    return mode, interval_minutes, hour, minute, weekdays


@guild_api_manager
async def _api_embeds_schedule(request: web.Request, guild_id: int) -> web.Response:
    """Programa un embed como anuncio (misma tabla/worker que los anuncios de
    texto de /settings, con embed_json en la columna nueva)."""
    data = await _json_body(request)
    if data is None:
        return web.json_response({"error": "body inválido"}, status=400)
    content_mode, payload, preview, err = _extract_content(data)
    if err:
        return web.json_response({"error": err}, status=400)
    channel, denied = await _embed_target_channel(
        request, guild_id, _to_int(data.get("channel_id"))
    )
    if denied is not None:
        return denied

    if content_mode == "layout_v2":
        # Mintea los custom_id de botones de rol UNA vez, acá: el JSON con los
        # custom_id ya horneados es lo que queda guardado en embed_json, así
        # que cada disparo periódico del anuncio reutiliza el mismo mapeo
        # (nunca se re-mintea en el loop de anuncios.py). Por eso el chequeo
        # de roles va ANTES de acuñar nada: un anuncio programado sobrevive a
        # reinicios y se dispara solo, así que un botón mal formado acá queda
        # repartiendo el rol para siempre.
        layout = data["layout"]
        denied = await _reject_unassignable_roles(request, guild_id, layout)
        if denied is not None:
            return denied
        assignments = assign_button_custom_ids(layout)
        await _register_role_buttons(request.app["bot"], guild_id, assignments)
        payload = json.dumps(layout)

    # `mode` es la cadencia del anuncio (interval/daily/weekly), distinta de content_mode.
    parsed_schedule = _parse_announcement_schedule(data)
    if isinstance(parsed_schedule, web.Response):
        return parsed_schedule
    mode, interval_minutes, hour, minute, weekdays = parsed_schedule

    delete_after = _to_int(data.get("delete_after_seconds"))
    if delete_after is not None and not (1 <= delete_after <= 86400):
        return web.json_response(
            {"error": "delete_after_seconds debe estar entre 1 y 86400"}, status=400
        )

    session = await get_session(request)
    new_id = await add_scheduled_announcement(
        guild_id,
        channel.id,
        preview,
        mode,
        int(session["user_id"]),
        interval_minutes=interval_minutes,
        hour=hour,
        minute=minute,
        embed_json=payload,
        content_mode=content_mode,
        delete_after_seconds=delete_after,
        weekdays=weekdays,
    )
    if new_id is None:
        return web.json_response(
            {
                "error": "límite de anuncios programados alcanzado — elimina uno desde /settings en Discord"
            },
            status=409,
        )
    await _log_audit(
        request,
        guild_id,
        "embeds.schedule",
        detail=f"channel_id={channel.id} mode={mode}",
    )
    return web.json_response({"id": new_id})


@guild_api_manager
async def _api_anuncios_get(request: web.Request, guild_id: int) -> web.Response:
    announcements = await list_scheduled_announcements(guild_id)
    announcements = [_with_str_channel_id(a) for a in announcements]
    count, max_limit, is_premium = await get_scheduled_announcements_quota(guild_id)
    locale = await i18n.guild_locale(guild_id)
    variables = get_available_placeholders("announcement", locale=locale)
    return web.json_response(
        {
            "announcements": announcements,
            "count": count,
            "max": max_limit,
            "is_premium": is_premium,
            "variables": variables,
        }
    )


@guild_api_manager
async def _api_anuncio_get(request: web.Request, guild_id: int) -> web.Response:
    announcement_id = _to_int(request.match_info.get("announcement_id"))
    if announcement_id is None:
        return web.json_response({"error": "id inválido"}, status=400)
    announcement = await get_scheduled_announcement(guild_id, announcement_id)
    if not announcement:
        return web.json_response({"error": "anuncio no encontrado"}, status=404)
    locale = await i18n.guild_locale(guild_id)
    variables = get_available_placeholders("announcement", locale=locale)
    return web.json_response(
        {"announcement": _with_str_channel_id(announcement), "variables": variables}
    )


@guild_api_manager
async def _api_anuncios_post(request: web.Request, guild_id: int) -> web.Response:
    data = await _json_body(request)
    if data is None:
        return web.json_response({"error": "body inválido"}, status=400)

    message = (data.get("message") or "").strip()
    if not message:
        return web.json_response(
            {"error": "el mensaje no puede estar vacío"}, status=400
        )
    if len(message) > 2000:
        return web.json_response(
            {"error": "el mensaje no puede superar 2000 caracteres"}, status=400
        )

    # Validar placeholders en el mensaje para el contexto de anuncios
    locale = await i18n.guild_locale(guild_id)
    vars_found = extract_variables_from_text(message)
    var_errors = validate_variables(vars_found, "announcement", locale=locale)
    if var_errors:
        return web.json_response({"error": var_errors[0]}, status=400)

    channel, denied = await _resolve_target_channel(
        request, guild_id, _to_int(data.get("channel_id")), require_embeds=False
    )
    if denied is not None:
        return denied

    parsed_schedule = _parse_announcement_schedule(data)
    if isinstance(parsed_schedule, web.Response):
        return parsed_schedule
    mode, interval_minutes, hour, minute, weekdays = parsed_schedule

    delete_after = _to_int(data.get("delete_after_seconds"))
    if delete_after is not None and not (1 <= delete_after <= 86400):
        return web.json_response(
            {"error": "delete_after_seconds debe estar entre 1 y 86400"}, status=400
        )

    session = await get_session(request)
    new_id = await add_scheduled_announcement(
        guild_id,
        channel.id,
        message,
        mode,
        int(session["user_id"]),
        interval_minutes=interval_minutes,
        hour=hour,
        minute=minute,
        embed_json=None,
        content_mode="plain_text",
        delete_after_seconds=delete_after,
        weekdays=weekdays,
    )
    if new_id is None:
        return web.json_response(
            {"error": "Has alcanzado el máximo de anuncios para este servidor."},
            status=409,
        )
    await _log_audit(
        request,
        guild_id,
        "anuncios.create",
        detail=f"id={new_id} channel_id={channel.id} mode={mode}",
    )
    announcement = await get_scheduled_announcement(guild_id, new_id)
    return web.json_response(
        {"id": new_id, "announcement": _with_str_channel_id(announcement)}, status=201
    )


@guild_api_manager
async def _api_anuncio_put(request: web.Request, guild_id: int) -> web.Response:
    announcement_id = _to_int(request.match_info.get("announcement_id"))
    if announcement_id is None:
        return web.json_response({"error": "id inválido"}, status=400)

    existing = await get_scheduled_announcement(guild_id, announcement_id)
    if not existing:
        return web.json_response({"error": "anuncio no encontrado"}, status=404)

    data = await _json_body(request)
    if data is None:
        return web.json_response({"error": "body inválido"}, status=400)

    message = (data.get("message") or "").strip()
    if not message:
        return web.json_response(
            {"error": "el mensaje no puede estar vacío"}, status=400
        )
    if len(message) > 2000:
        return web.json_response(
            {"error": "el mensaje no puede superar 2000 caracteres"}, status=400
        )

    # Validar placeholders en el mensaje para el contexto de anuncios
    locale = await i18n.guild_locale(guild_id)
    vars_found = extract_variables_from_text(message)
    var_errors = validate_variables(vars_found, "announcement", locale=locale)
    if var_errors:
        return web.json_response({"error": var_errors[0]}, status=400)

    channel, denied = await _resolve_target_channel(
        request, guild_id, _to_int(data.get("channel_id")), require_embeds=False
    )
    if denied is not None:
        return denied

    parsed_schedule = _parse_announcement_schedule(data)
    if isinstance(parsed_schedule, web.Response):
        return parsed_schedule
    mode, interval_minutes, hour, minute, weekdays = parsed_schedule

    delete_after = _to_int(data.get("delete_after_seconds"))
    if delete_after is not None and not (1 <= delete_after <= 86400):
        return web.json_response(
            {"error": "delete_after_seconds debe estar entre 1 y 86400"}, status=400
        )

    ok = await update_scheduled_announcement(
        guild_id,
        announcement_id,
        channel.id,
        message,
        mode,
        interval_minutes=interval_minutes,
        hour=hour,
        minute=minute,
        # El formulario de Anuncios no tiene UI de embeds -- preservar lo que
        # ya tenía en vez de forzar plain_text/None acá, para no borrar el
        # embed de un anuncio viejo (de cuando este endpoint sí lo aceptaba)
        # con solo tocar el canal o el horario.
        embed_json=existing["embed_json"],
        content_mode=existing["content_mode"],
        delete_after_seconds=delete_after,
        weekdays=weekdays,
    )
    if not ok:
        return web.json_response(
            {"error": "no se pudo actualizar el anuncio"}, status=500
        )

    await _log_audit(
        request,
        guild_id,
        "anuncios.update",
        detail=f"id={announcement_id} channel_id={channel.id} mode={mode}",
    )
    announcement = await get_scheduled_announcement(guild_id, announcement_id)
    return web.json_response(
        {"updated": True, "announcement": _with_str_channel_id(announcement)}
    )


@guild_api_manager
async def _api_anuncio_delete(request: web.Request, guild_id: int) -> web.Response:
    announcement_id = _to_int(request.match_info.get("announcement_id"))
    if announcement_id is None:
        return web.json_response({"error": "id inválido"}, status=400)

    removed = await remove_scheduled_announcement(guild_id, announcement_id)
    if not removed:
        return web.json_response({"error": "anuncio no encontrado"}, status=404)

    await _log_audit(
        request, guild_id, "anuncios.delete", detail=f"id={announcement_id}"
    )
    return web.json_response({"deleted": True})


# ---------------- Embeds compartidos por link ----------------


def _valid_share_id(share_id: str) -> bool:
    """Formato de los ids que emite generate_unique_share_id (alfanuméricos,
    8+). El rango laxo evita que un id malformado llegue a la DB o a un
    redirect."""
    return share_id.isalnum() and 4 <= len(share_id) <= 32


@guild_api_manager
async def _api_embeds_share(request: web.Request, guild_id: int) -> web.Response:
    """Genera un link compartible con el contenido del editor. Mismo shape de
    body que /embeds/send (embeds + send_options), misma validación."""
    data = await _json_body(request)
    if data is None:
        return web.json_response({"error": "body inválido"}, status=400)
    embeds, err = _extract_embeds(data)
    if err:
        return web.json_response({"error": err}, status=400)
    options = sanitize_send_options(data.get("send_options"))
    opts_err = validate_send_options(options)
    if opts_err:
        return web.json_response({"error": opts_err}, status=400)
    payload = {"embeds": embeds}
    if options:
        payload["send_options"] = options
    result = await add_shared_embed(json.dumps(payload), guild_id)
    if result is None:
        return web.json_response(
            {
                "error": "límite diario de links compartidos alcanzado — intenta de nuevo mañana"
            },
            status=429,
        )
    share_id, expires_at = result
    locale = request.query.get("locale")
    if not locale or locale not in ("es", "en", "ru", "ja", "de"):
        referer = request.headers.get("Referer", "")
        m = re.search(r"/(es|en|ru|ja|de)/", referer)
        locale = m.group(1) if m else "es"
    return web.json_response(
        {
            "share_id": share_id,
            "url": f"{LANDING_URL}/{locale}/perfil?share={share_id}",
            "expires_at": expires_at,
        }
    )


async def _api_embeds_share_get(request: web.Request) -> web.Response:
    """Público y sin scope de guild: el payload se pide desde el panel de
    cualquier servidor, incluso antes de haber elegido uno."""
    share_id = request.match_info.get("share_id", "")
    payload = await get_shared_embed(share_id) if _valid_share_id(share_id) else None
    if payload is None:
        return web.json_response(
            {"error": "Este link ya expiró o no existe"}, status=404
        )
    return web.json_response(json.loads(payload))


def _template_row_to_json(t: dict, used_by: list[str] | None = None) -> dict:
    content_mode = t.get("content_mode") or "classic_embed"
    out = {
        "id": t["id"],
        "name": t["name"],
        "content_mode": content_mode,
        "message": t.get("message"),
        # None si la plantilla no guarda opciones de envío (el caso común).
        "send_options": extract_send_options(t["embed_json"]),
        "used_by": used_by or [],
        "created_at": t["created_at"],
        "updated_at": t["updated_at"],
    }
    if content_mode == "layout_v2":
        out["layout"] = json.loads(t["embed_json"])
    elif content_mode == "plain_text":
        out["embeds"] = []
    else:
        # classic_embed / composite. Siempre una lista, incluso para plantillas
        # viejas guardadas como dict suelto (normalize_embeds_json las envuelve).
        out["embeds"] = normalize_embeds_json(t["embed_json"])
        out["buttons"] = extract_buttons(t["embed_json"]) or []
    return out


@guild_api_manager
async def _api_embed_templates_get(request: web.Request, guild_id: int) -> web.Response:
    templates = await list_embed_templates(guild_id)
    usage = await get_templates_usage_map(guild_id)
    return web.json_response(
        {
            "templates": [
                _template_row_to_json(t, usage.get(t["id"])) for t in templates
            ],
            "total": len(templates),
            "limit": embed_template_limit(guild_id),
        }
    )


def _template_body(
    data: dict | None,
) -> tuple[str, str, str, str | None] | web.Response:
    """Valida el body de POST/PUT de plantillas: (name, embed_json, content_mode,
    message) o una respuesta de error. embed_json nunca es None (columna NOT
    NULL) — se guarda '[]' cuando el modo no usa embeds.

    'plain_text' y 'composite' se validan acá mismo (mismo criterio que
    _api_server_event_put, sin restricción de variables por tipo de evento
    porque una plantilla no está atada a uno). 'classic_embed'/'layout_v2'
    delegan en _extract_content, que además comparte /embeds/schedule."""
    if data is None:
        return web.json_response({"error": "body inválido"}, status=400)
    name = str(data.get("name") or "").strip()[:100]
    if not name:
        return web.json_response(
            {"error": "la plantilla necesita un nombre"}, status=400
        )

    content_mode = data.get("content_mode") or "classic_embed"

    if content_mode == "plain_text":
        message = data.get("message") or ""
        if not isinstance(message, str):
            return web.json_response({"error": "el mensaje debe ser texto"}, status=400)
        if len(message) > 2000:
            return web.json_response(
                {"error": "el mensaje no puede superar los 2000 caracteres"},
                status=400,
            )
        return name, "[]", "plain_text", message

    if content_mode == "composite":
        message = data.get("message") or ""
        embeds = data.get("embeds")
        buttons = data.get("buttons")
        options = sanitize_send_options(data.get("send_options"))

        if not isinstance(message, str):
            return web.json_response({"error": "el mensaje debe ser texto"}, status=400)
        if len(message) > 2000:
            return web.json_response(
                {"error": "el mensaje no puede superar los 2000 caracteres"},
                status=400,
            )

        has_embeds = bool(embeds and isinstance(embeds, list) and len(embeds) > 0)
        has_buttons = bool(buttons and isinstance(buttons, list) and len(buttons) > 0)

        payload_dict: dict = {}
        if has_embeds:
            embed_err = validate_embeds_payload(embeds)
            if embed_err:
                return web.json_response({"error": embed_err}, status=400)
            payload_dict["embeds"] = embeds
        if has_buttons:
            btn_err = validate_buttons_payload(buttons)
            if btn_err:
                return web.json_response({"error": btn_err}, status=400)
            payload_dict["buttons"] = buttons
        if options:
            opts_err = validate_send_options(options)
            if opts_err:
                return web.json_response({"error": opts_err}, status=400)
            payload_dict["send_options"] = options

        return (
            name,
            json.dumps(payload_dict) if payload_dict else "[]",
            "composite",
            message,
        )

    content_mode, payload, _preview, err = _extract_content(data)
    if err:
        return web.json_response({"error": err}, status=400)
    return name, payload, content_mode, None


@guild_api_manager
async def _api_embed_templates_post(
    request: web.Request, guild_id: int
) -> web.Response:
    parsed = _template_body(await _json_body(request))
    if isinstance(parsed, web.Response):
        return parsed
    name, payload, content_mode, message = parsed
    new_id = await add_embed_template(guild_id, name, payload, content_mode, message)
    if new_id is None:
        return web.json_response(
            {
                "error": "límite de plantillas alcanzado — elimina una antes de guardar otra"
            },
            status=409,
        )
    await _log_audit(request, guild_id, "embed_template.create", detail=name)
    return web.json_response({"id": new_id})


@guild_api_manager
async def _api_embed_template_put(request: web.Request, guild_id: int) -> web.Response:
    template_id = _to_int(request.match_info.get("template_id"))
    if template_id is None:
        return web.json_response({"error": "template_id inválido"}, status=400)
    parsed = _template_body(await _json_body(request))
    if isinstance(parsed, web.Response):
        return parsed
    name, payload, content_mode, message = parsed
    updated = await update_embed_template(
        template_id, guild_id, name, payload, content_mode, message
    )
    if not updated:
        return web.json_response({"error": "plantilla no encontrada"}, status=404)
    await _log_audit(request, guild_id, "embed_template.update", detail=name)
    return web.json_response({"updated": True})


@guild_api_manager
async def _api_embed_template_delete(
    request: web.Request, guild_id: int
) -> web.Response:
    template_id = _to_int(request.match_info.get("template_id"))
    if template_id is None:
        return web.json_response({"error": "template_id inválido"}, status=400)
    # No se borra en silencio una plantilla que un evento sigue usando — el
    # evento quedaría con una referencia colgante sin que nadie se entere.
    usage = await get_templates_usage_map(guild_id)
    used_by = usage.get(template_id)
    if used_by:
        return web.json_response(
            {
                "error": f"esta plantilla está en uso por: {', '.join(used_by)} — desvincúlala antes de borrarla",
                "used_by": used_by,
            },
            status=409,
        )
    deleted = await delete_embed_template(template_id, guild_id)
    if deleted:
        await _log_audit(
            request,
            guild_id,
            "embed_template.delete",
            detail=f"template_id={template_id}",
        )
    return web.json_response({"deleted": deleted})


# ─── API: Eventos del Servidor (Bienvenidas, Despedidas, Boost) ─────────────


@guild_api
async def _api_server_events_get(request: web.Request, guild_id: int) -> web.Response:
    locale = await i18n.guild_locale(guild_id)
    events = await list_server_events(guild_id)
    events = {k: _with_str_channel_id(v) for k, v in events.items()}
    variables = get_available_placeholders(locale=locale)
    return web.json_response(
        {
            "events": events,
            "variables": variables,
        }
    )


@guild_api
async def _api_server_event_get(request: web.Request, guild_id: int) -> web.Response:
    event_type = request.match_info.get("event_type", "").lower()
    if event_type not in EVENT_TYPES:
        return web.json_response({"error": "tipo de evento inválido"}, status=400)
    locale = await i18n.guild_locale(guild_id)
    event = await get_server_event(guild_id, event_type)
    event = _with_str_channel_id(event)
    variables = get_available_placeholders(event_type, locale=locale)
    return web.json_response(
        {
            "event": event,
            "variables": variables,
        }
    )


@guild_api
async def _api_server_event_put(request: web.Request, guild_id: int) -> web.Response:
    event_type = request.match_info.get("event_type", "").lower()
    if event_type not in EVENT_TYPES:
        return web.json_response({"error": "tipo de evento inválido"}, status=400)

    data = await _json_body(request)
    if data is None:
        return web.json_response({"error": "body inválido"}, status=400)

    enabled = bool(data.get("enabled", False))
    raw_channel_id = data.get("channel_id")
    channel_id = _to_int(raw_channel_id) if raw_channel_id is not None else None

    # Si se activa el evento o se pasa channel_id, validar que el canal sea válido
    if channel_id is not None or enabled:
        if channel_id is None:
            return web.json_response(
                {"error": "debes seleccionar un canal para activar el evento"},
                status=400,
            )
        channel, denied = await _resolve_target_channel(
            request, guild_id, channel_id, require_embeds=False
        )
        if denied is not None:
            return denied

    raw_template_id = data.get("template_id")
    template_id = _to_int(raw_template_id) if raw_template_id is not None else None

    if template_id is not None:
        # Modo "referencia a plantilla": el contenido lo valida/guarda la
        # plantilla en su propio POST/PUT, acá solo se verifica pertenencia al
        # guild (mismo chequeo IDOR que get_embed_template ya hace). El
        # contenido inline previo (si lo había) se conserva sin tocar por si
        # el evento se desvincula de la plantilla más adelante.
        tpl = await get_embed_template(template_id, guild_id)
        if tpl is None:
            return web.json_response({"error": "plantilla no encontrada"}, status=400)
        prev = await get_server_event(guild_id, event_type, resolve_template=False)
        prev_enabled = prev.get("enabled", False) if prev else False
        event = await set_server_event(
            guild_id=guild_id,
            event_type=event_type,
            enabled=enabled,
            channel_id=channel_id,
            content_mode=(prev.get("content_mode") if prev else None) or "plain_text",
            message=prev.get("message") if prev else None,
            embed_json=prev.get("embed_json") if prev else None,
            template_id=template_id,
        )
        await _log_audit(
            request,
            guild_id,
            f"events.{event_type}.update",
            detail=f"template_id={template_id}, channel={channel_id}",
        )
        if prev_enabled != enabled:
            action_name = (
                f"events.{event_type}.enabled"
                if enabled
                else f"events.{event_type}.disabled"
            )
            await _log_audit(
                request, guild_id, action_name, detail=f"channel={channel_id}"
            )
        return web.json_response({"saved": True, "event": _with_str_channel_id(event)})

    # Si no se pasó template_id, verificar si se envió contenido inline (legacy)
    # o si se trata de una actualización del configurador (desvincular plantilla o guardar sin plantilla).
    has_inline_payload = any(
        k in data
        for k in (
            "content_mode",
            "message",
            "embeds",
            "layout",
            "buttons",
            "send_options",
        )
    )

    if not has_inline_payload:
        prev = await get_server_event(guild_id, event_type, resolve_template=False)
        prev_enabled = prev.get("enabled", False) if prev else False
        has_legacy_content = bool(
            prev
            and (
                (prev.get("message") and prev.get("message").strip())
                or (
                    prev.get("embed_json")
                    and prev.get("embed_json") != "null"
                    and prev.get("embed_json") != "[]"
                )
            )
        )
        if enabled and not has_legacy_content:
            return web.json_response(
                {"error": "debes seleccionar una plantilla para activar el evento"},
                status=400,
            )
        event = await set_server_event(
            guild_id=guild_id,
            event_type=event_type,
            enabled=enabled,
            channel_id=channel_id,
            content_mode=(prev.get("content_mode") if prev else None) or "plain_text",
            message=prev.get("message") if prev else None,
            embed_json=prev.get("embed_json") if prev else None,
            template_id=None,
        )
        await _log_audit(
            request,
            guild_id,
            f"events.{event_type}.update",
            detail=f"template_id=None, channel={channel_id}",
        )
        if prev_enabled != enabled:
            action_name = (
                f"events.{event_type}.enabled"
                if enabled
                else f"events.{event_type}.disabled"
            )
            await _log_audit(
                request, guild_id, action_name, detail=f"channel={channel_id}"
            )
        return web.json_response({"saved": True, "event": _with_str_channel_id(event)})

    content_mode = data.get("content_mode") or "plain_text"
    if content_mode not in ("plain_text", "classic_embed", "layout_v2", "composite"):
        return web.json_response(
            {"error": f"modo de contenido inválido: {content_mode}"}, status=400
        )

    saved_message: str | None = None
    saved_embed_json: str | None = None

    locale = await i18n.guild_locale(guild_id)

    if content_mode == "plain_text":
        message = data.get("message") or ""
        if not isinstance(message, str):
            return web.json_response({"error": "el mensaje debe ser texto"}, status=400)
        if len(message) > 2000:
            return web.json_response(
                {"error": "el mensaje no puede superar los 2000 caracteres"},
                status=400,
            )
        if enabled and not message.strip():
            return web.json_response(
                {
                    "error": "el mensaje de texto no puede estar vacío si el evento está activo"
                },
                status=400,
            )
        var_errors = validate_content_variables(
            "plain_text", message, event_type, locale=locale
        )
        if var_errors:
            return web.json_response({"error": var_errors[0]}, status=400)
        saved_message = message

    elif content_mode == "classic_embed":
        embeds = data.get("embeds")
        if not embeds:
            return web.json_response(
                {"error": "debes configurar al menos un embed"}, status=400
            )
        embed_err = validate_embeds_payload(embeds)
        if embed_err:
            return web.json_response({"error": embed_err}, status=400)

        options = sanitize_send_options(data.get("send_options"))
        opts_err = validate_send_options(options)
        if opts_err:
            return web.json_response({"error": opts_err}, status=400)

        payload = {"embeds": embeds, "send_options": options} if options else embeds
        var_errors = validate_content_variables(
            "classic_embed", payload, event_type, locale=locale
        )
        if var_errors:
            return web.json_response({"error": var_errors[0]}, status=400)

        saved_embed_json = json.dumps(payload)

    elif content_mode == "layout_v2":
        layout = data.get("layout")
        if not layout:
            return web.json_response(
                {"error": "debes configurar la estructura del layout"}, status=400
            )
        layout_err = validate_layout_v2_payload(layout)
        if layout_err:
            return web.json_response({"error": layout_err}, status=400)

        if has_file_block(layout.get("blocks")):
            return web.json_response(
                {
                    "error": "los bloques de archivo no se pueden guardar en eventos — usa URLs de imágenes"
                },
                status=400,
            )

        options = sanitize_send_options(data.get("send_options"))
        opts_err = validate_send_options(options)
        if opts_err:
            return web.json_response({"error": opts_err}, status=400)

        if options:
            layout["send_options"] = options

        var_errors = validate_content_variables(
            "layout_v2", layout, event_type, locale=locale
        )
        if var_errors:
            return web.json_response({"error": var_errors[0]}, status=400)
        saved_embed_json = json.dumps(layout)

    elif content_mode == "composite":
        message = data.get("message") or ""
        embeds = data.get("embeds")
        buttons = data.get("buttons")
        options = sanitize_send_options(data.get("send_options"))

        if not isinstance(message, str):
            return web.json_response({"error": "el mensaje debe ser texto"}, status=400)
        if len(message) > 2000:
            return web.json_response(
                {"error": "el mensaje no puede superar los 2000 caracteres"},
                status=400,
            )

        has_text = bool(message.strip())
        has_embeds = bool(embeds and isinstance(embeds, list) and len(embeds) > 0)
        has_buttons = bool(buttons and isinstance(buttons, list) and len(buttons) > 0)

        if enabled and not (has_text or has_embeds or has_buttons):
            return web.json_response(
                {
                    "error": "debes configurar al menos un mensaje de texto o embed si el evento está activo"
                },
                status=400,
            )

        if has_text:
            var_errors = validate_content_variables(
                "plain_text", message, event_type, locale=locale
            )
            if var_errors:
                return web.json_response({"error": var_errors[0]}, status=400)
            saved_message = message

        payload_dict = {}
        if has_embeds:
            embed_err = validate_embeds_payload(embeds)
            if embed_err:
                return web.json_response({"error": embed_err}, status=400)
            var_errors = validate_content_variables(
                "classic_embed", embeds, event_type, locale=locale
            )
            if var_errors:
                return web.json_response({"error": var_errors[0]}, status=400)
            payload_dict["embeds"] = embeds

        if has_buttons:
            btn_err = validate_buttons_payload(buttons)
            if btn_err:
                return web.json_response({"error": btn_err}, status=400)
            payload_dict["buttons"] = buttons

        if options:
            opts_err = validate_send_options(options)
            if opts_err:
                return web.json_response({"error": opts_err}, status=400)
            var_errors = validate_content_variables(
                "classic_embed",
                {"embeds": [], "send_options": options},
                event_type,
                locale=locale,
            )
            if var_errors:
                return web.json_response({"error": var_errors[0]}, status=400)
            payload_dict["send_options"] = options

        if payload_dict:
            saved_embed_json = json.dumps(payload_dict)

    # Estado previo para auditar cambios de activación
    prev = await get_server_event(guild_id, event_type)
    prev_enabled = prev.get("enabled", False) if prev else False

    event = await set_server_event(
        guild_id=guild_id,
        event_type=event_type,
        enabled=enabled,
        channel_id=channel_id,
        content_mode=content_mode,
        message=saved_message,
        embed_json=saved_embed_json,
    )

    await _log_audit(
        request,
        guild_id,
        f"events.{event_type}.update",
        detail=f"mode={content_mode}, channel={channel_id}",
    )
    if prev_enabled != enabled:
        action_name = (
            f"events.{event_type}.enabled"
            if enabled
            else f"events.{event_type}.disabled"
        )
        await _log_audit(request, guild_id, action_name, detail=f"channel={channel_id}")

    return web.json_response({"saved": True, "event": _with_str_channel_id(event)})


@guild_api
async def _api_server_event_test(request: web.Request, guild_id: int) -> web.Response:
    ip = _client_ip(request)
    if not _rate_ok(_rate_post, ip, 5):
        return web.json_response(
            {"error": "demasiados intentos de envío — espera unos segundos"},
            status=429,
        )

    event_type = request.match_info.get("event_type", "").lower()
    if event_type not in EVENT_TYPES:
        return web.json_response({"error": "tipo de evento inválido"}, status=400)

    data = await _json_body(request)
    guild = _bot_guild(request, guild_id)
    locale = await i18n.guild_locale(guild_id)

    # Si mandan datos de prueba en el body, usarlos; de lo contrario leer de DB
    content_override = None
    channel_id = None

    if data:
        channel_id = _to_int(data.get("channel_id"))
        raw_test_template_id = data.get("template_id")
        if raw_test_template_id is not None:
            # Permite probar una plantilla recién elegida en el selector antes
            # de guardar el evento — mismo contenido que vería dispatch al
            # resolver template_id, sin esperar al submit.
            test_template_id = _to_int(raw_test_template_id)
            tpl = (
                await get_embed_template(test_template_id, guild_id)
                if test_template_id is not None
                else None
            )
            if tpl is None:
                return web.json_response(
                    {"error": "plantilla no encontrada"}, status=400
                )
            content_override = {
                "guild_id": guild_id,
                "event_type": event_type,
                "enabled": True,
                "channel_id": channel_id,
                "content_mode": tpl["content_mode"],
                "message": tpl["message"],
                "embed_json": tpl["embed_json"],
            }
        elif data.get("content_mode"):
            content_mode = data.get("content_mode")
            message = data.get("message")
            embed_json = None
            if content_mode == "classic_embed" and data.get("embeds"):
                embeds = data.get("embeds")
                opts = sanitize_send_options(data.get("send_options"))
                payload = {"embeds": embeds, "send_options": opts} if opts else embeds
                embed_json = json.dumps(payload)
                var_errs = validate_content_variables(
                    "classic_embed", payload, event_type, locale=locale
                )
                if var_errs:
                    return web.json_response(
                        {"error": var_errs[0], "details": var_errs}, status=400
                    )
            elif content_mode == "composite":
                payload_dict = {}
                if data.get("embeds"):
                    embeds = data.get("embeds")
                    var_errs = validate_content_variables(
                        "classic_embed", embeds, event_type, locale=locale
                    )
                    if var_errs:
                        return web.json_response(
                            {"error": var_errs[0], "details": var_errs}, status=400
                        )
                    payload_dict["embeds"] = embeds
                if data.get("buttons"):
                    payload_dict["buttons"] = data.get("buttons")
                opts = sanitize_send_options(data.get("send_options"))
                if opts:
                    payload_dict["send_options"] = opts
                if payload_dict:
                    embed_json = json.dumps(payload_dict)
                if message:
                    var_errs = validate_content_variables(
                        "plain_text", message, event_type, locale=locale
                    )
                    if var_errs:
                        return web.json_response(
                            {"error": var_errs[0], "details": var_errs}, status=400
                        )
            elif content_mode == "layout_v2" and data.get("layout"):
                layout = data.get("layout")
                opts = sanitize_send_options(data.get("send_options"))
                if opts:
                    layout["send_options"] = opts
                embed_json = json.dumps(layout)
                var_errs = validate_content_variables(
                    "layout_v2", layout, event_type, locale=locale
                )
                if var_errs:
                    return web.json_response(
                        {"error": var_errs[0], "details": var_errs}, status=400
                    )
            elif content_mode == "plain_text" and message:
                var_errs = validate_content_variables(
                    "plain_text", message, event_type, locale=locale
                )
                if var_errs:
                    return web.json_response(
                        {"error": var_errs[0], "details": var_errs}, status=400
                    )

            content_override = {
                "guild_id": guild_id,
                "event_type": event_type,
                "enabled": True,
                "channel_id": channel_id,
                "content_mode": content_mode,
                "message": message,
                "embed_json": embed_json,
            }

    cog = request.app["bot"].get_cog("ServerEvents")
    if not cog:
        return web.json_response(
            {"error": "el sistema de eventos no está disponible"}, status=503
        )

    ok, err = await cog.dispatch_server_event(
        event_type=event_type,
        guild=guild,
        member=None,
        test_channel_id=channel_id,
        is_test=True,
        mock_context=True,
        content_override=content_override,
    )
    if not ok:
        return web.json_response({"error": err or "error enviando prueba"}, status=400)

    await _log_audit(
        request,
        guild_id,
        f"events.{event_type}.test",
        detail=f"channel={channel_id}",
    )
    return web.json_response({"sent": True})


@guild_api
async def _api_server_event_delete(request: web.Request, guild_id: int) -> web.Response:
    event_type = request.match_info.get("event_type", "").lower()
    if event_type not in EVENT_TYPES:
        return web.json_response({"error": "tipo de evento inválido"}, status=400)

    deleted = await delete_server_event(guild_id, event_type)
    if deleted:
        await _log_audit(request, guild_id, f"events.{event_type}.delete", detail="")
    return web.json_response({"deleted": deleted})


# ---------------- API: emojis, validación en vivo y subida de imágenes ------


@guild_api_manager
async def _api_emojis(request: web.Request, guild_id: int) -> web.Response:
    """Emojis custom del guild, para la pestaña Emoji del popover de inserción."""
    guild = _bot_guild(request, guild_id)
    emojis = [
        {"id": str(e.id), "name": e.name, "animated": e.animated, "url": str(e.url)}
        for e in guild.emojis
    ]
    return web.json_response({"emojis": emojis})


@guild_api_manager
async def _api_embeds_validate(request: web.Request, guild_id: int) -> web.Response:
    """Validación en vivo para el modo JSON del editor: corre el mismo
    validador del backend (una sola fuente de verdad, sin duplicar el schema
    en el cliente) y devuelve el error específico o ok."""
    data = await _json_body(request)
    if data is None:
        return web.json_response({"error": "body inválido"}, status=400)
    if (data.get("content_mode") or "classic_embed") == "layout_v2":
        err = validate_layout_v2_payload(data.get("layout"))
    else:
        err = validate_embeds_payload(data.get("embeds"))
    return web.json_response({"ok": err is None, "error": err})


# Firmas mágicas de los formatos de imagen que acepta el uploader del editor.
async def _read_capped_body(request: web.Request, max_bytes: int) -> bytes | None:
    """Lee el cuerpo del request en streaming con un tope PROPIO, o None si lo
    supera.

    La app corre con el client_max_size default de aiohttp (1 MiB, lo fija un
    test a propósito: es el tope que protege a /webhooks/polar y al resto de
    los endpoints JSON) y `request.read()` lo aplica siempre -- así que una
    subida de 1 a 8/10 MB (los topes de MAX_EMBED_IMAGE_UPLOAD_BYTES y
    MAX_LAYOUT_FILE_UPLOAD_BYTES) fallaba con un 413 en texto plano de aiohttp
    aunque el handler dijera aceptarla. Leer de `request.content` no pasa por
    ese tope, así que los dos handlers de subida fijan el suyo acá, sin subir
    el límite global."""
    chunks: list[bytes] = []
    total = 0
    async for chunk in request.content.iter_chunked(65536):
        total += len(chunk)
        if total > max_bytes:
            return None
        chunks.append(chunk)
    return b"".join(chunks)


def _sniff_image(data: bytes) -> str | None:
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return ".png"
    if data[:3] == b"\xff\xd8\xff":
        return ".jpg"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return ".gif"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return ".webp"
    return None


async def _store_upload(data: bytes, guild_id: int, ext: str) -> str | None:
    """Sube bytes de imagen (ya validados por _sniff_image) a R2.

    La key deriva del md5 del CONTENIDO: subir dos veces la misma imagen
    produce la misma key (el segundo put pisa el primero en R2, sin objeto
    duplicado), y el frontend además ofrece "reusar archivo ya subido" para ni
    siquiera repetir el request."""
    digest = hashlib.md5(data, usedforsecurity=False).hexdigest()
    return await asyncio.to_thread(
        r2.upload_image_bytes_sync, f"panel-upload:{digest}", data, guild_id, ext
    )


_rate_upload: LRUDict = LRUDict(512)
# El playground llama a simulate_message -> generation.generate_markov_reply,
# el mismo motor caro (query + build/generate en el ThreadPoolExecutor
# default compartido con TODOS los guilds) que la generación real, y no
# tenía ningún límite -- cualquier admin autenticado podía golpearlo en loop
# desde el navegador y degradar la generación de Markov de otros servidores.
_rate_playground: LRUDict = LRUDict(512)
_rate_premium_checkout: LRUDict = LRUDict(512)


@guild_api_manager
async def _api_embeds_upload(request: web.Request, guild_id: int) -> web.Response:
    ip = _client_ip(request)
    if not _rate_ok(_rate_upload, ip, 10):
        return web.json_response({"error": "rate limit"}, status=429)
    if not r2.images_available():
        return web.json_response(
            {"error": "almacenamiento de imágenes no configurado"}, status=503
        )
    max_bytes = env_int("MAX_EMBED_IMAGE_UPLOAD_BYTES", 8 * 1024 * 1024)
    if request.content_length and request.content_length > max_bytes:
        return web.json_response(
            {"error": f"la imagen supera el máximo de {max_bytes // (1024 * 1024)} MB"},
            status=413,
        )
    data = await _read_capped_body(request, max_bytes)
    if data is None:
        return web.json_response(
            {"error": f"la imagen supera el máximo de {max_bytes // (1024 * 1024)} MB"},
            status=413,
        )
    if not data:
        return web.json_response({"error": "archivo vacío"}, status=400)
    ext = _sniff_image(data)
    if ext is None:
        return web.json_response(
            {"error": "el archivo no es una imagen válida (png, jpg, gif o webp)"},
            status=400,
        )
    url = await _store_upload(data, guild_id, ext)
    if url is None:
        return web.json_response(
            {"error": "no se pudo subir la imagen, intenta de nuevo"}, status=502
        )
    await record_uploaded_image(guild_id, url)
    return web.json_response({"url": url})


@guild_api_manager
async def _api_embeds_uploads_get(request: web.Request, guild_id: int) -> web.Response:
    """Últimas imágenes subidas desde el editor de este guild, para el
    selector de reutilización — R2 ya dedupe por contenido, esto es solo el
    índice de qué URLs subió el guild."""
    return web.json_response({"urls": await list_uploaded_images(guild_id)})


@guild_api_manager
async def _api_embeds_resolve_gif(request: web.Request, guild_id: int) -> web.Response:
    """Resuelve un link de tenor.com/view/... al .gif animado real (Fase 4)
    — el navegador no puede pegarle a tenor.com directo por CORS, así que
    esto corre del lado del servidor. `url: null` (no un error) si no se
    pudo resolver -- el frontend cae al aviso manual de siempre."""
    ip = _client_ip(request)
    if not _rate_ok(_rate_upload, ip, 10):
        return web.json_response({"error": "rate limit"}, status=429)
    data = await _json_body(request)
    if data is None:
        return web.json_response({"error": "body inválido"}, status=400)
    url = (data.get("url") or "").strip()
    if not url:
        return web.json_response({"error": "falta la url"}, status=400)
    resolved = await resolve_tenor_gif_url(url)
    return web.json_response({"url": resolved})


# ---------------- API: bloques File de Layout V2 ----------------
#
# Un bloque File de Components V2 necesita el archivo real adjunto al MISMO
# mensaje (Discord exige la referencia "attachment://<filename>", no una URL
# — ver el comentario grande de layout_v2.py). Eso descarta subir directo a
# R2 como las imágenes de embeds: acá no hace falta persistencia entre
# sesiones (Fase 2 ronda 2 los dejó fuera de Programar y de plantillas por
# eso mismo), solo un puente corto entre "el usuario elige el archivo en el
# editor" y "hace click en Enviar ahora", segundos o minutos después.
#
# _pending_layout_files es un dict en memoria del proceso de Python, sin
# tocar disco ni R2. NOTA PARA EL FUTURO: si alguna vez el bot corre con más
# de un worker/proceso (hoy es uno solo), esto se rompe en silencio — un
# upload que cae en el worker A y un /embeds/send que cae en el worker B no
# van a encontrar la entrada. El día que eso pase, esta tabla necesita mudarse
# a algo compartido entre procesos (Redis, o directo R2 con TTL corto).
#
# No se sube por el mismo endpoint que las imágenes de embeds (Content-Type
# application/octet-stream, igual patrón) porque tampoco comparte su
# validación: acá no se sniffean magic bytes de imagen -- puede ser
# cualquier tipo de archivo, es justamente lo que distingue un bloque File de
# un MediaGallery.

MAX_LAYOUT_FILE_UPLOAD_BYTES = env_int("MAX_LAYOUT_FILE_UPLOAD_BYTES", 10 * 1024 * 1024)
_PENDING_LAYOUT_FILE_TTL = 600  # 10 minutos
_MAX_PENDING_LAYOUT_FILES = 200  # tope defensivo de memoria del proceso

_pending_layout_files: dict[str, dict] = {}


def _prune_pending_layout_files() -> None:
    now = time.monotonic()
    expired = [k for k, v in _pending_layout_files.items() if v["expires_at"] <= now]
    for k in expired:
        del _pending_layout_files[k]


@guild_api_manager
async def _api_layout_file_upload(request: web.Request, guild_id: int) -> web.Response:
    ip = _client_ip(request)
    if not _rate_ok(_rate_upload, ip, 10):
        return web.json_response({"error": "rate limit"}, status=429)
    filename = (request.match_info.get("filename") or "").strip()
    if not filename:
        return web.json_response({"error": "falta el nombre del archivo"}, status=400)
    if len(filename) > MAX_FILENAME_LEN:
        return web.json_response(
            {
                "error": f"el nombre del archivo supera los {MAX_FILENAME_LEN} caracteres"
            },
            status=400,
        )
    max_bytes = MAX_LAYOUT_FILE_UPLOAD_BYTES
    if request.content_length and request.content_length > max_bytes:
        return web.json_response(
            {
                "error": f"el archivo supera el máximo de {max_bytes // (1024 * 1024)} MB"
            },
            status=413,
        )
    data = await _read_capped_body(request, max_bytes)
    if data is None:
        return web.json_response(
            {
                "error": f"el archivo supera el máximo de {max_bytes // (1024 * 1024)} MB"
            },
            status=413,
        )
    if not data:
        return web.json_response({"error": "archivo vacío"}, status=400)
    _prune_pending_layout_files()
    if len(_pending_layout_files) >= _MAX_PENDING_LAYOUT_FILES:
        return web.json_response(
            {
                "error": "demasiadas subidas pendientes en el servidor, intenta en unos minutos"
            },
            status=429,
        )
    upload_id = secrets.token_urlsafe(16)
    _pending_layout_files[upload_id] = {
        "data": data,
        "filename": filename,
        "guild_id": guild_id,
        "expires_at": time.monotonic() + _PENDING_LAYOUT_FILE_TTL,
    }
    return web.json_response({"upload_id": upload_id, "filename": filename})


def _resolve_layout_files(
    blocks, guild_id: int
) -> tuple[list[discord.File], list[str], str | None]:
    """Recorre el layout en el mismo orden que build_layout_view/_build_block
    y resuelve cada bloque "file" a un discord.File real, leyendo (sin
    todavía borrar) de _pending_layout_files. Devuelve
    (files_en_orden, upload_ids_usados, error) — el caller borra
    upload_ids_usados de _pending_layout_files recién si el envío sale bien
    (así un fallo de permisos no obliga a resubir el archivo)."""
    _prune_pending_layout_files()
    files: list[discord.File] = []
    used: list[str] = []
    seen_filenames: dict[str, int] = {}

    def walk(items) -> str | None:
        for b in items or []:
            kind = b.get("type")
            if kind == "container":
                err = walk(b.get("children"))
                if err:
                    return err
            elif kind == "file":
                upload_id = b.get("upload_id")
                entry = _pending_layout_files.get(upload_id)
                if entry is None or entry["guild_id"] != guild_id:
                    return (
                        "un archivo adjunto expiró o no se encontró — vuelve a elegirlo"
                    )
                filename = entry["filename"]
                # Discord exige nombres de adjunto únicos por mensaje -- pasa
                # si el mismo archivo se usa en dos bloques (ej. "Duplicar
                # bloque"). Mismos bytes, filename distinto por instancia.
                count = seen_filenames.get(filename, 0)
                seen_filenames[filename] = count + 1
                if count:
                    stem, dot, ext = filename.rpartition(".")
                    filename = f"{stem or filename} ({count + 1}){dot}{ext}"
                files.append(discord.File(io.BytesIO(entry["data"]), filename=filename))
                used.append(upload_id)
        return None

    err = walk(blocks)
    return files, used, err


# ---------------- Auth OAuth2 ----------------


def _avatar_url(user: dict) -> str:
    avatar = user.get("avatar")
    if avatar:
        return f"https://cdn.discordapp.com/avatars/{user['id']}/{avatar}.png?size=128"
    discriminator = user.get("discriminator", "0")
    if discriminator and discriminator != "0":
        try:
            index = int(discriminator) % 5
        except (ValueError, TypeError):
            index = 0
    else:
        try:
            index = (int(user["id"]) >> 22) % 6
        except (ValueError, TypeError, KeyError):
            index = 0
    return f"https://cdn.discordapp.com/embed/avatars/{index}.png"


async def _auth_login(request: web.Request) -> web.StreamResponse:
    session = await get_session(request)
    state = secrets.token_urlsafe(24)
    session["oauth_state"] = state
    # La landing de Premium no puede abrir checkout todavía: primero hay que
    # elegir un guild. Solo conserva los dos planes conocidos y un locale de
    # la lista soportada; así el destino post-login nunca acepta una URL que
    # venga libremente del navegador.
    q = getattr(request, "query", {})
    plan = q.get("plan") if isinstance(q, dict) or hasattr(q, "get") else None
    locale = q.get("locale", "es") if isinstance(q, dict) or hasattr(q, "get") else "es"
    if locale not in ("es", "en", "ru", "ja", "de"):
        locale = "es"
    from_target = (
        (q.get("from") or q.get("return_to"))
        if isinstance(q, dict) or hasattr(q, "get")
        else None
    )
    if plan in ("monthly", "annual"):
        session["auth_return_to"] = f"/{locale}/perfil/servidores?plan={plan}"
    elif (
        from_target
        and from_target.startswith("/")
        and not from_target.startswith("//")
        and from_target != "landing"
    ):
        session["auth_return_to"] = from_target
    else:
        session["auth_return_to"] = f"/{locale}/perfil/servidores"
    params = urlencode(
        {
            "client_id": DISCORD_CLIENT_ID,
            "redirect_uri": f"{DASHBOARD_BASE_URL}/auth/callback",
            "response_type": "code",
            "scope": "identify email guilds",
            "state": state,
        }
    )
    raise web.HTTPFound(f"https://discord.com/oauth2/authorize?{params}")


def _login_failed(request: web.Request, reason: str, **extra) -> None:
    obs_hooks.security(
        "auth.login_failure",
        reason=reason,
        result="failure",
        source_id=obs_events.source_id(_client_ip(request)),
        **extra,
    )


async def _auth_callback(request: web.Request) -> web.StreamResponse:
    if not _rate_ok(_rate_auth_callback, _client_ip(request), 10):
        raise web.HTTPFound("/auth/error")
    session = await get_session(request)
    code = request.query.get("code")
    state = request.query.get("state")
    if not code or not state or state != session.pop("oauth_state", None):
        _login_failed(request, "oauth_state_invalid")
        raise web.HTTPFound("/auth/error")

    try:
        http = request.app["http"]
        # Canje del code por access_token (grant authorization_code).
        async with http.post(
            f"{_DISCORD_API}/oauth2/token",
            data={
                "client_id": DISCORD_CLIENT_ID,
                "client_secret": DISCORD_CLIENT_SECRET,
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": f"{DASHBOARD_BASE_URL}/auth/callback",
            },
        ) as r:
            if r.status != 200:
                _login_failed(request, "token_exchange_failed", http_status=r.status)
                raise web.HTTPFound("/auth/error")
            access = (await r.json()).get("access_token")

        # Quién es el usuario.
        async with http.get(
            f"{_DISCORD_API}/users/@me", headers={"Authorization": f"Bearer {access}"}
        ) as r:
            if r.status != 200:
                _login_failed(
                    request, "discord_user_fetch_failed", http_status=r.status
                )
                raise web.HTTPFound("/auth/error")
            user = await r.json()

        # Guilds del usuario, para verificar que administre alguno.
        async with http.get(
            f"{_DISCORD_API}/users/@me/guilds",
            headers={"Authorization": f"Bearer {access}"},
        ) as r:
            if r.status != 200:
                _login_failed(
                    request, "discord_guilds_fetch_failed", http_status=r.status
                )
                raise web.HTTPFound("/auth/error")
            user_guilds = await r.json()
    except (aiohttp.ClientError, asyncio.TimeoutError):
        log.exception("Fallo llamando a la API de Discord en el callback OAuth2")
        _login_failed(request, "discord_api_unreachable")
        raise web.HTTPFound("/auth/error")

    # Autenticación ≠ autorización: cualquier cuenta de Discord inicia sesión (el Centro
    # de Privacidad es para toda persona cuyos datos pueda tratar Purgito). Quién puede
    # administrar servidores lo decide `can_manage`; no se concede ningún permiso nuevo.
    manage = _filter_manage_guilds(user_guilds)

    session["user_id"] = user["id"]
    session["can_manage"] = bool(manage)
    session["username"] = user.get("global_name") or user.get("username") or "admin"
    session["avatar_url"] = _avatar_url(user)
    session["email"] = user.get("email") or ""
    # Solo server-side (cookie cifrada): se usa para consultar /users/@me/guilds.
    session["access_token"] = access
    # Id de esta sesión puntual (no del usuario): revoke_session lo marca en
    # logout para invalidarla server-side -- ver _session_logged_in.
    session["sid"] = secrets.token_urlsafe(16)
    # Precarga el cache: /users/@me/guilds tiene rate limit estricto por token
    # (~1 req/s) y sin esto el primer request autenticado recibiría 429.
    _user_guilds_cache[user["id"]] = (time.monotonic() + _GUILDS_CACHE_TTL, manage)
    # Si llegó desde el selector de Premium o una página previa, vuelve a su destino con
    # el idioma preservado. Cualquier otro login vuelve a /perfil/servidores.
    obs_hooks.security("auth.login_success", user_id=user["id"], result="ok")
    return_to = session.pop("auth_return_to", "/es/perfil/servidores")
    if not manage and "/perfil/privacidad" not in return_to:
        # Sin servidores que administrar, lo único útil es el Centro de Privacidad.
        lang = return_to.split("/")[1] if return_to.startswith("/") else "es"
        if lang not in ("es", "en", "ru", "ja", "de"):
            lang = "es"
        return_to = f"/{lang}/perfil/privacidad"
    raise web.HTTPFound(return_to)


async def _revoke_discord_token(request: web.Request, access_token: str) -> None:
    """Revoca el access_token en Discord. Best-effort a propósito: si Discord
    está caído o tarda, no puede trabar el logout -- revoke_session ya es la
    protección primaria del lado de Purgito. Sin esto, un access_token
    filtrado ANTES del logout (XSS, log, SESSION_SECRET comprometido) seguía
    siendo un bearer token válido contra la API real de Discord
    (identify/email/guilds) aun después de que la víctima se desloguea acá --
    revoke_session solo corta el acceso al dashboard de Purgito, no a Discord."""
    try:
        http = request.app["http"]
        async with http.post(
            f"{_DISCORD_API}/oauth2/token/revoke",
            data={
                "client_id": DISCORD_CLIENT_ID,
                "client_secret": DISCORD_CLIENT_SECRET,
                "token": access_token,
                "token_type_hint": "access_token",
            },
        ):
            pass
    except (aiohttp.ClientError, asyncio.TimeoutError):
        log.warning("No se pudo revocar el access_token en Discord durante el logout")


async def _auth_logout(request: web.Request) -> web.StreamResponse:
    session = await get_session(request)
    # Sin esto, un re-login del mismo user reutilizaría la lista de guilds del token anterior.
    _user_guilds_cache.pop(session.get("user_id"), None)
    # Server-side: sin esto, una copia de la cookie tomada antes del logout
    # (XSS, log, dispositivo compartido) seguiría autenticando -- ver
    # _session_logged_in. session.invalidate() de abajo solo borra la cookie
    # de ESTE navegador.
    sid = session.get("sid")
    if sid:
        await revoke_session(sid)
        obs_hooks.security("auth.logout", user_id=session.get("user_id"))
    access_token = session.get("access_token")
    if access_token:
        await _revoke_discord_token(request, access_token)
    q = getattr(request, "query", {})
    locale = q.get("locale", "es") if isinstance(q, dict) or hasattr(q, "get") else "es"
    if locale not in ("es", "en", "ru", "ja", "de"):
        locale = "es"
    session.invalidate()
    raise web.HTTPFound(f"/{locale}/")


async def _api_me(request: web.Request) -> web.Response:
    """Quién soy. Lo consume el navbar de la landing, que ahora vive en el mismo
    origen (purgito.app): la llamada es same-origin y la cookie viaja sola, sin
    CORS de por medio.

    Sin sesión responde 200 con logged_in=False, nunca 401: el navbar solo
    decide qué variante pintar y un 401 ensuciaría la consola del navegador.
    """
    session = await get_session(request)
    body = {"logged_in": False}
    if await _session_logged_in(session):
        avatar_url = session.get("avatar_url")
        if not avatar_url and session.get("user_id"):
            try:
                uid = int(session["user_id"])
                index = (uid >> 22) % 6
                avatar_url = f"https://cdn.discordapp.com/embed/avatars/{index}.png"
            except Exception:
                avatar_url = ""
        body = {
            "logged_in": True,
            # El id es el snowflake de Discord: la cabecera del perfil saca de
            # ahí la fecha de creación de la cuenta, sin pedir nada más.
            "user_id": session.get("user_id", ""),
            "name": session.get("username", ""),
            "avatar_url": avatar_url or "",
            "email": session.get("email", ""),
        }
    # no-store obligatorio: la respuesta es por usuario y delante hay Cloudflare.
    return web.json_response(body, headers={"Cache-Control": "no-store"})


# ─── Centro de Privacidad (backend) ───────────────────────────────────────────
# Todo actúa SOLO sobre la persona autenticada (session["user_id"]): ningún endpoint acepta un
# user_id en la ruta, la query o el cuerpo. Los POST/PUT pasan por la defensa CSRF de Origin.


async def _privacy_user_id(request: web.Request) -> int | None:
    session = await get_session(request)
    if not await _session_logged_in(session):
        return None
    return _to_int(session.get("user_id"))


async def _privacy_state(user_id: int) -> dict:
    excl = await get_user_exclusion(GLOBAL_EXCLUSION_GUILD_ID, user_id)
    reqs = await privacy_requests.user_requests(user_id)
    return {
        "exclusion": {
            "enabled": bool(
                excl and (excl["exclude_learning"] or excl["exclude_interaction"])
            ),
            "since": excl["created_at"] if excl else None,
        },
        "requests": reqs,
        "deadline_days": privacy_requests.REQUEST_DEADLINE_DAYS,
        "rights": await privacy_rights.user_requests(user_id),
        "rights_deadline_days": privacy_rights.DEADLINE_DAYS,
        "rights_kinds": list(privacy_rights.RIGHT_KINDS),
        "rights_note_max": privacy_rights.NOTE_MAX,
        "rights_blocking_days": privacy_rights.BLOCKING_DEADLINE_DAYS,
    }


async def _api_me_privacy_get(request: web.Request) -> web.Response:
    user_id = await _privacy_user_id(request)
    if user_id is None:
        return web.json_response({"error": "no autenticado"}, status=401)
    return web.json_response(
        await _privacy_state(user_id), headers={"Cache-Control": "no-store"}
    )


async def _api_me_privacy_exclusion_put(request: web.Request) -> web.Response:
    """Exclusión GLOBAL y persistente: el bot deja de aprender de la persona y de interactuar
    con ella en todos los servidores. Es la misma fila que escribe /privacidad."""
    user_id = await _privacy_user_id(request)
    if user_id is None:
        return web.json_response({"error": "no autenticado"}, status=401)
    data = await _json_body(request)
    enabled = (data or {}).get("enabled")
    if not isinstance(enabled, bool):
        return web.json_response({"error": "enabled debe ser true o false"}, status=400)
    await set_user_exclusion(GLOBAL_EXCLUSION_GUILD_ID, user_id, enabled, enabled)
    log.info("privacy.exclusion: user=%s enabled=%s (api)", user_id, enabled)
    return web.json_response(
        await _privacy_state(user_id), headers={"Cache-Control": "no-store"}
    )


async def _api_me_privacy_requests_post(request: web.Request) -> web.Response:
    """Solicita la eliminación de todos sus datos. Se registra al instante y se procesa de
    forma diferida (plazo máximo de 7 días naturales, con reintentos). Pedir de nuevo con una
    solicitud abierta devuelve la misma (200) en vez de duplicarla."""
    user_id = await _privacy_user_id(request)
    if user_id is None:
        return web.json_response({"error": "no autenticado"}, status=401)
    req, created = await privacy_requests.create_request(user_id, source="api")
    log.info("privacy.request: id=%s created=%s (api)", req["id"], created)
    body = {
        "request": {
            k: req[k] for k in ("id", "status", "created_at", "due_at", "attempts")
        },
        "created": created,
    }
    return web.json_response(
        body, status=201 if created else 200, headers={"Cache-Control": "no-store"}
    )


async def _api_me_privacy_rights_post(request: web.Request) -> web.Response:
    """Otras solicitudes de derechos (acceso, rectificación, oposición, portabilidad, limitación...).
    La identidad sale SIEMPRE de la sesión; el cuerpo solo trae `right` y un `note` opcional corto."""
    user_id = await _privacy_user_id(request)
    if user_id is None:
        return web.json_response({"error": "no autenticado"}, status=401)
    data = await _json_body(request) or {}
    right = data.get("right")
    note = data.get("note", "")
    email = data.get("email")
    if (
        not isinstance(right, str)
        or not isinstance(note, str)
        or not isinstance(email, (str, type(None)))
    ):
        return web.json_response({"error": "datos no válidos"}, status=400)
    try:
        req = await privacy_rights.create(user_id, right, note, email)
    except privacy_rights.RightsError as e:
        return web.json_response({"error": str(e)}, status=400)
    return web.json_response(
        {
            "request": req,
            # Acuse de recibo (Ley 21.719 art. 11): número, fecha de recepción y plazo de respuesta.
            "receipt": {
                "id": req["id"],
                "received_at": req["created_at"],
                "due_at": req["due_at"],
            },
            "deadline_days": privacy_rights.deadline_days(right),
        },
        status=201,
        headers={"Cache-Control": "no-store"},
    )


async def _api_me_privacy_export_get(request: web.Request) -> web.Response:
    user_id = await _privacy_user_id(request)
    if user_id is None:
        return web.json_response({"error": "no autenticado"}, status=401)
    data = await build_user_export(user_id)
    bot = request.app["bot"]
    payload = export_payload(
        user_id,
        data,
        discord.utils.utcnow().isoformat(),
        lambda gid: getattr(bot.get_guild(gid), "name", None),
    )
    return web.Response(
        text=json.dumps(payload, ensure_ascii=False, indent=2),
        content_type="application/json",
        headers={
            "Cache-Control": "no-store",
            "Content-Disposition": 'attachment; filename="purgito_mis_datos.json"',
        },
    )


async def _auth_error(request: web.Request) -> web.Response:
    # HTML autocontenido: la hoja de estilos del panel ya no existe.
    if request.query.get("reason") == "no_guilds":
        message = (
            "Necesitas el permiso <em>Gestionar servidor</em> en algún servidor "
            "para poder administrar Purgito."
        )
    else:
        message = (
            "No se pudo completar el inicio de sesión con Discord. Intenta de nuevo."
        )
    body = (
        "<!DOCTYPE html><html lang='es'><head><meta charset='UTF-8'>"
        "<meta name='viewport' content='width=device-width, initial-scale=1.0'>"
        "<title>Purgito · Acceso denegado</title>"
        f"<style>{_AUTH_ERROR_STYLE}</style></head>"
        "<body><div><h1>Acceso denegado</h1>"
        f"<p>{message}</p>"
        "<a href='/auth/login'>Volver a intentar</a>"
        "</div></body></html>"
    )
    return web.Response(text=body, content_type="text/html", charset="utf-8")


# ---------------- Polar.sh (premium) ----------------

# Cliente único para toda la vida del proceso; el httpx interno se libera al
# terminar el proceso.
_polar: Polar | None = (
    Polar(access_token=POLAR_ACCESS_TOKEN, server=POLAR_SERVER)
    if POLAR_ACCESS_TOKEN
    else None
)

_POLAR_ACTIVATE = ("subscription.active", "subscription.resumed")
_POLAR_DEACTIVATE = ("subscription.paused", "subscription.revoked")
# subscription.created dispara con status "trialing" cuando el producto tiene
# free trial. Sin esto, alguien que arranca un trial no tiene premium hasta que
# Polar cobra el primer pago una semana después — justo lo que rompe el trial.
# subscription.active ya cubre altas sin trial y la conversión trial→pago;
# set_premium es idempotente (INSERT OR IGNORE). subscription.revoked cubre
# "trial terminó sin método de pago válido".
_POLAR_TRIAL_STATUS = "trialing"
# Un reembolso NO implica por sí solo que la suscripción se revoque -- son
# decisiones independientes en el modelo de Polar (confirmado: el objeto
# Refund trae su propio campo `revoke_benefits`, separado del `status` del
# reembolso). refund.created dispara "regardless of status" (incluye
# pending/failed), así que además hay que esperar a status="succeeded".
# order.refunded no sirve para esto: ese payload es un Order y no trae
# revoke_benefits, solo refunded_amount/total_amount (full vs. parcial).
_POLAR_REFUND_TYPES = ("refund.created", "refund.updated")
_POLAR_REFUND_SUCCEEDED_STATUS = "succeeded"


def _polar_plan_note(product_id) -> str:
    if product_id == POLAR_PRODUCT_ID_ANNUAL:
        return "Polar — anual"
    if product_id == POLAR_PRODUCT_ID_MONTHLY:
        return "Polar — mensual"
    return "Polar"


def _polar_plan_label(product_id) -> str | None:
    """Nombre de plan para mostrarle al usuario en /perfil/facturacion --
    distinto de _polar_plan_note (esa es la nota interna de premium_guilds)."""
    if product_id == POLAR_PRODUCT_ID_ANNUAL:
        return "Anual"
    if product_id == POLAR_PRODUCT_ID_MONTHLY:
        return "Mensual"
    return None


@guild_api
async def _api_premium_get(request: web.Request, guild_id: int) -> web.Response:
    """Estado premium del guild -- visible para cualquier admin (MANAGE_GUILD).

    A propósito no incluye plan/nota/fechas de facturación: eso es privado
    de quien compró la suscripción, no de todo admin del servidor. Ver
    /api/me/billing.

    payment_issue sí se expone acá, a diferencia del resto de la
    facturación: "el pago está fallando" no es un dato privado de quien
    paga, es información operativa que cualquier admin necesita para poder
    actuar -- avisarle al comprador, o que pague de otro método -- antes de
    que el premium desaparezca de golpe cuando Polar termine de reintentar
    y revoque la suscripción (AUDITORIA_SEGURIDAD.md §6, identificado y sin
    implementar hasta ahora). El status "past_due" ya se guardaba en
    premium_subscriptions desde que llega el webhook subscription.updated;
    acá solo se lee y se traduce a un booleano, sin tocar _webhook_polar."""
    sub = await get_premium_subscription(guild_id)
    payment_issue = bool(sub and sub.get("status") == "past_due")
    return web.json_response(
        {"premium": is_premium_guild(guild_id), "payment_issue": payment_issue}
    )


@guild_api
async def _api_premium_checkout(request: web.Request, guild_id: int) -> web.Response:
    # Zona protegida (ver CLAUDE.md): esto solo CREA la sesión de checkout en
    # Polar -- la activación real de premium pasa por _webhook_polar (ya
    # rate-limitado aparte), así que este límite no puede interferir con ella.
    # Generoso a propósito: el botón del dashboard ya se desactiva al click
    # (ver landing/js/tabs/premium.js) y solo vuelve a habilitarse si esta
    # llamada falla o el admin abandona el checkout de Polar y reintenta --
    # unos pocos reintentos legítimos por minuto tienen que entrar de sobra.
    if not _rate_ok(_rate_premium_checkout, _client_ip(request), 8):
        return web.json_response({"error": "demasiadas solicitudes"}, status=429)
    data = await _json_body(request)
    plan = (data or {}).get("plan")
    if plan not in ("monthly", "annual"):
        return web.json_response(
            {"error": "plan inválido: usa 'monthly' o 'annual'"}, status=400
        )
    if _polar is None:
        log.error("Checkout premium pedido pero POLAR_ACCESS_TOKEN no está configurado")
        return web.json_response({"error": "pagos no disponibles"}, status=502)
    product_id = (
        POLAR_PRODUCT_ID_MONTHLY if plan == "monthly" else POLAR_PRODUCT_ID_ANNUAL
    )
    session = await get_session(request)
    try:
        checkout = await _polar.checkouts.create_async(
            request={
                "products": [product_id],
                "metadata": {"guild_id": str(guild_id)},
                # Ata el customer de Polar a la cuenta de Purgito que hizo el
                # checkout -- sin esto no hay forma fiable de saber quién
                # compró (ver auditoría de facturación). Vuelve tal cual en
                # cada evento de suscripción como event.data.customer.external_id,
                # y es lo único que _webhook_polar usa como purchaser_user_id.
                "external_customer_id": str(session["user_id"]),
                # La página de éxito del panel ya no existe: se vuelve a la
                # landing hasta que el sitio nuevo defina su propio destino.
                # {CHECKOUT_ID} lo reemplaza Polar al redirigir; no interpolar acá.
                "success_url": f"{LANDING_URL}?checkout_id={{CHECKOUT_ID}}",
            }
        )
    except Exception as exc:
        if "insufficient_scope" in str(exc):
            log.error(
                "Polar rechazó el checkout por permisos insuficientes del token "
                "(guild %s, plan %s, server %s). Verifica que POLAR_ACCESS_TOKEN "
                "sea un token de organización con permisos para crear checkouts y "
                "que apunte al entorno correcto.",
                guild_id,
                plan,
                POLAR_SERVER,
            )
            return web.json_response(
                {"error": "no se pudo iniciar el pago, intenta de nuevo más tarde"},
                status=502,
            )
        log.exception(
            "Fallo creando checkout de Polar (guild %s, plan %s)", guild_id, plan
        )
        return web.json_response(
            {"error": "no se pudo iniciar el pago, intenta de nuevo más tarde"},
            status=502,
        )
    return web.json_response({"checkout_url": checkout.url})


async def _api_me_billing(request: web.Request) -> web.Response:
    """Suscripciones de Polar que pertenecen al usuario autenticado -- filtra
    por purchaser_user_id, no por MANAGE_GUILD: administrar un servidor no es
    ser el dueño de su facturación (ver auditoría de facturación).

    Vista informativa a propósito: plan, estado, trial, período actual,
    próxima renovación y si hay una cancelación programada. Cambiar de plan,
    método de pago, cancelar o ver facturas queda en el Customer Portal de
    Polar -- ver _api_me_billing_portal."""
    session = await get_session(request)
    if not await _session_logged_in(session):
        return web.json_response({"error": "no autenticado"}, status=401)
    if not _can_administer(session):
        return web.json_response({"error": "acceso denegado"}, status=403)
    rows = await list_premium_subscriptions_by_purchaser(str(session["user_id"]))
    bot = request.app["bot"]
    subscriptions = [
        {
            "guild_id": str(r["guild_id"]),
            "guild_name": getattr(bot.get_guild(r["guild_id"]), "name", None),
            "plan": _polar_plan_label(r["product_id"]),
            "status": r["status"],
            "is_trialing": r["status"] == _POLAR_TRIAL_STATUS,
            "current_period_start": r["current_period_start"],
            "current_period_end": r["current_period_end"],
            "trial_end": r["trial_end"],
            "cancel_at_period_end": bool(r["cancel_at_period_end"]),
            "can_manage": bool(r["customer_id"]) and _polar is not None,
        }
        for r in rows
    ]
    return web.json_response(
        {"subscriptions": subscriptions}, headers={"Cache-Control": "no-store"}
    )


async def _api_me_billing_portal(request: web.Request) -> web.Response:
    """Link de acceso al Customer Portal de Polar para el botón "Gestionar
    suscripción" de /perfil/facturacion -- generado server-side y atado al
    customer_id real de la suscripción del usuario autenticado, en vez de un
    link genérico. El customer_id nunca se manda al frontend."""
    session = await get_session(request)
    if not await _session_logged_in(session):
        return web.json_response({"error": "no autenticado"}, status=401)
    if not _can_administer(session):
        return web.json_response({"error": "acceso denegado"}, status=403)
    if _polar is None:
        return web.json_response({"error": "pagos no disponibles"}, status=502)
    data = await _json_body(request)
    guild_id = _to_int((data or {}).get("guild_id"))
    if guild_id is None:
        return web.json_response({"error": "guild_id inválido"}, status=400)
    rows = await list_premium_subscriptions_by_purchaser(str(session["user_id"]))
    row = next((r for r in rows if r["guild_id"] == guild_id), None)
    if row is None or not row["customer_id"]:
        return web.json_response(
            {"error": "no encontramos una suscripción tuya para ese servidor"},
            status=404,
        )
    try:
        customer_session = await _polar.customer_sessions.create_async(
            request={"customer_id": row["customer_id"]}
        )
    except Exception:
        log.exception(
            "Fallo creando customer session de Polar (guild %s, customer %s)",
            guild_id,
            row["customer_id"],
        )
        return web.json_response(
            {"error": "no se pudo generar el link, intenta de nuevo más tarde"},
            status=502,
        )
    return web.json_response(
        {"portal_url": customer_session.customer_portal_url},
        headers={"Cache-Control": "no-store"},
    )


def _polar_event_timestamp(event, payload: dict | None) -> datetime | None:
    """El `timestamp` del sobre del webhook (cuándo Polar generó ESTE evento
    puntual, no cuándo llegó acá) -- lo usa _webhook_polar para no dejar que
    un reintento tardío de un evento viejo pise el estado de uno más nuevo.
    None si no se pudo determinar: mejor no bloquear el evento que arriesgar
    descartar uno legítimo por un parseo que falló."""
    if event is not None:
        ts = getattr(event, "timestamp", None)
        return ts if isinstance(ts, datetime) else None
    raw = (payload or {}).get("timestamp")
    if not isinstance(raw, str):
        return None
    try:
        return datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None


def _polar_subscription_fields(event, payload: dict | None) -> dict:
    """Campos descriptivos (nunca de pago) de la suscripción para
    premium_subscriptions -- mismo patrón dual event/payload que
    _polar_event_timestamp, porque polar-sdk 0.31.7 no modela todos los
    tipos de evento (ver WebhookUnknownTypeError más abajo).

    `purchaser_user_id` sale de `customer.external_id`, que es justo lo que
    vuelve cuando el checkout mandó `external_customer_id` (ver
    _api_premium_checkout) -- None para suscripciones creadas antes de ese
    cambio, o si el comprador nunca pasó por nuestro checkout."""

    def _iso(value) -> str | None:
        return value.isoformat() if isinstance(value, datetime) else None

    if event is not None:
        data = event.data
        customer = getattr(data, "customer", None)
        return {
            "subscription_id": getattr(data, "id", None),
            "customer_id": getattr(data, "customer_id", None),
            "purchaser_user_id": getattr(customer, "external_id", None),
            "product_id": getattr(data, "product_id", None),
            "status": getattr(data, "status", None),
            "current_period_start": _iso(getattr(data, "current_period_start", None)),
            "current_period_end": _iso(getattr(data, "current_period_end", None)),
            "trial_start": _iso(getattr(data, "trial_start", None)),
            "trial_end": _iso(getattr(data, "trial_end", None)),
            "cancel_at_period_end": getattr(data, "cancel_at_period_end", None),
            "canceled_at": _iso(getattr(data, "canceled_at", None)),
        }
    # Fallback de payload crudo (mismo caso que WebhookUnknownTypeError): los
    # timestamps de Polar en JSON ya vienen como ISO 8601, no hace falta
    # parsearlos -- se guardan tal cual, igual que en todo el resto de la DB.
    data = (payload or {}).get("data")
    data = data if isinstance(data, dict) else {}
    customer = data.get("customer")
    customer = customer if isinstance(customer, dict) else {}
    return {
        "subscription_id": data.get("id"),
        "customer_id": data.get("customer_id"),
        "purchaser_user_id": customer.get("external_id"),
        "product_id": data.get("product_id"),
        "status": data.get("status"),
        "current_period_start": data.get("current_period_start"),
        "current_period_end": data.get("current_period_end"),
        "trial_start": data.get("trial_start"),
        "trial_end": data.get("trial_end"),
        "cancel_at_period_end": data.get("cancel_at_period_end"),
        "canceled_at": data.get("canceled_at"),
    }


async def _webhook_polar(request: web.Request) -> web.Response:
    # Público: Polar autentica con la firma Standard Webhooks, no con sesión.
    # Sin secret, validate_event firmaría con clave vacía y cualquiera podría
    # forjar un evento válido (premium gratis): mejor rechazar de plano.
    if not POLAR_WEBHOOK_SECRET:
        log.error(
            "Webhook de Polar recibido pero POLAR_WEBHOOK_SECRET no está configurado"
        )
        obs_hooks.security(
            "webhook.rejected",
            endpoint="/webhooks/polar",
            reason="secret_not_configured",
        )
        return web.json_response({"error": "webhook no configurado"}, status=503)
    # Generoso a propósito (ver _rate_webhook_polar): esto es un backstop
    # contra flood, no un límite funcional -- Polar no debería tropezar con él.
    if not _rate_ok(_rate_webhook_polar, _client_ip(request), 60, window=60.0):
        return web.json_response({"error": "rate limit"}, status=429)
    body = await request.read()
    payload: dict | None = None
    try:
        event = validate_event(body, dict(request.headers), POLAR_WEBHOOK_SECRET)
        event_type = event.TYPE
        metadata = getattr(event.data, "metadata", None) or {}
        product_id = getattr(event.data, "product_id", None)
        status = getattr(event.data, "status", None)
        revoke_benefits = getattr(event.data, "revoke_benefits", None)
    except WebhookVerificationError:
        log.warning(
            "Webhook de Polar con firma inválida desde %s "
            "(¿ataque o POLAR_WEBHOOK_SECRET mal configurado?)",
            _client_ip(request),
        )
        obs_hooks.security(
            "webhook.signature_invalid",
            endpoint="/webhooks/polar",
            source_id=obs_events.source_id(_client_ip(request)),
        )
        return web.json_response({"error": "firma inválida"}, status=403)
    except WebhookUnknownTypeError:
        # Firma válida pero polar-sdk 0.31.7 no modela el tipo (les pasa a
        # subscription.paused/resumed): se saca lo necesario del JSON crudo,
        # que ya fue verificado.
        #
        # Con su propio try anidado: una excepción levantada DENTRO de un
        # bloque `except` no la atrapa el `except Exception` de abajo, sale
        # del handler entero. Esta es justo la rama que parsea JSON sin tipar
        # -- la que más lo necesita -- y un body que no sea un objeto (una
        # lista, o "data" como string) tumbaba el request con un 500, que es
        # lo que el catch-all de abajo existe para evitar.
        try:
            event = None
            payload = json.loads(body)
            if not isinstance(payload, dict):
                raise TypeError("el payload del webhook no es un objeto JSON")
            event_type = payload.get("type")
            data = payload.get("data")
            data = data if isinstance(data, dict) else {}
            metadata = data.get("metadata") or {}
            product_id = data.get("product_id")
            status = data.get("status")
            revoke_benefits = data.get("revoke_benefits")
        except Exception:
            log.exception(
                "Webhook de Polar de tipo no modelado con payload inesperado (firma OK)"
            )
            obs_hooks.security(
                "webhook.rejected", endpoint="/webhooks/polar", reason="payload_invalid"
            )
            return web.json_response({"error": "payload inválido"}, status=400)
    except Exception:
        # Firma válida (o el body ni llegó a esa altura) pero el payload no
        # tiene la forma esperada -- JSON inválido, o JSON válido que no
        # matchea el schema de Polar para ese event_type (ValidationError de
        # pydantic al armar el modelo tipado). Sin este catch-all, cualquiera
        # de estos dos casos tumbaba el handler con un 500 no controlado en
        # vez de un 4xx -- y un 500 hace que Polar reintente contra algo que
        # nunca se va a resolver solo, agotando sus reintentos en vano.
        log.exception("Webhook de Polar con payload inesperado (firma OK)")
        obs_hooks.security(
            "webhook.rejected", endpoint="/webhooks/polar", reason="payload_invalid"
        )
        return web.json_response({"error": "payload inválido"}, status=400)

    # subscription.created con status "trialing" = arrancó un free trial:
    # cuenta como alta igual que subscription.active.
    is_trial_start = (
        event_type == "subscription.created" and status == _POLAR_TRIAL_STATUS
    )
    is_refund_event = event_type in _POLAR_REFUND_TYPES
    # revoke_benefits es la decisión explícita de Polar (o de quien emitió el
    # reembolso desde su dashboard) de que ESTE reembolso corta el acceso --
    # no todo reembolso lo hace (uno parcial, por ejemplo). status="succeeded"
    # porque refund.created dispara "regardless of status", incluyendo
    # pending/failed -- no hay que actuar hasta que el reembolso se concretó.
    is_refund_revoke = (
        is_refund_event
        and status == _POLAR_REFUND_SUCCEEDED_STATUS
        and bool(revoke_benefits)
    )

    # Metadatos de facturación (plan/estado/período/trial/cancelación
    # programada) para /perfil/facturacion -- independiente de si ESTE
    # evento puntual otorga o quita acceso. subscription.updated/canceled en
    # particular nunca están en _POLAR_ACTIVATE ni _POLAR_DEACTIVATE (no
    # deben tocar premium_guilds), pero son la única forma de enterarse de
    # un cancel_at_period_end o una renovación de período -- sin este bloque
    # el filtro de "ignorado" de abajo los descartaba sin guardar nada.
    if isinstance(event_type, str) and event_type.startswith("subscription."):
        sub_guild_id = _to_int(
            metadata.get("guild_id") if isinstance(metadata, dict) else None
        )
        if sub_guild_id is not None:
            sub_event_at = _polar_event_timestamp(event, payload)
            await upsert_premium_subscription(
                sub_guild_id,
                event_at=sub_event_at.isoformat() if sub_event_at is not None else None,
                **_polar_subscription_fields(event, payload),
            )

    if (
        event_type not in _POLAR_ACTIVATE + _POLAR_DEACTIVATE
        and not is_trial_start
        and not is_refund_event
    ):
        # INFO y no debug: nivel de log configurado en producción es INFO
        # (bot.py) -- un debug acá es invisible, y esta línea es la única
        # forma de notar en producción si Polar empieza a mandar un tipo de
        # evento relevante que el código todavía no reconoce.
        log.info("Webhook de Polar ignorado: %s (status=%s)", event_type, status)
        return web.json_response({"ok": True})

    guild_id = _to_int(metadata.get("guild_id") if isinstance(metadata, dict) else None)
    if guild_id is None:
        log.warning("Webhook de Polar %s sin guild_id válido en metadata", event_type)
        return web.json_response({"ok": True})

    if is_refund_event and not is_refund_revoke:
        # Reembolso real (parcial, o total sin revoke_benefits, o todavía no
        # "succeeded") que a propósito NO toca el acceso -- se loguea aparte
        # del "ignorado" genérico de arriba porque acá SÍ hay un guild_id
        # identificado, útil para reconciliar manualmente si hace falta.
        log.info(
            "Webhook de Polar %s para guild %s no revoca beneficios "
            "(status=%s, revoke_benefits=%s)",
            event_type,
            guild_id,
            status,
            revoke_benefits,
        )
        return web.json_response({"ok": True})

    # Polar no garantiza orden de entrega, y dos webhooks del mismo guild
    # pueden llegar casi simultáneos (reintentos en paralelo, o dos eventos
    # legítimos muy seguidos): el chequeo de "es más viejo que el último
    # aplicado" y el propio cambio de estado + el nuevo watermark se hacen
    # los tres como una sola operación atómica en
    # apply_premium_webhook_change (bajo _db_lock) -- si estuvieran
    # separados acá, dos requests concurrentes podrían leer el mismo
    # watermark viejo cada uno por su lado y los dos pasar el chequeo antes
    # de que cualquiera de los dos llegue a escribir nada.
    event_at = _polar_event_timestamp(event, payload)
    event_at_iso = event_at.isoformat() if event_at is not None else None

    if event_type in _POLAR_ACTIVATE or is_trial_start:
        note = _polar_plan_note(product_id)
        reason = "trial" if is_trial_start else "pago confirmado"
        was_new = await set_premium(guild_id, note, event_at_iso)
        if was_new is None:
            log.info(
                "Webhook de Polar %s para guild %s ignorado: más viejo que el "
                "último evento aplicado (entrega fuera de orden)",
                event_type,
                guild_id,
            )
        elif was_new:
            log.info(
                "Premium activado por Polar para guild %s (%s, %s)",
                guild_id,
                note,
                reason,
            )
        else:
            # Ya estaba premium (ej: subscription.active llega después de que
            # subscription.created ya activó el trial) — set_premium es
            # idempotente, no hay nada nuevo que reportar.
            log.debug(
                "Webhook de Polar %s (%s) para guild %s: ya estaba premium, sin cambios",
                event_type,
                reason,
                guild_id,
            )
    else:
        removed = await unset_premium(guild_id, event_at_iso)
        if removed is None:
            log.info(
                "Webhook de Polar %s para guild %s ignorado: más viejo que el "
                "último evento aplicado (entrega fuera de orden)",
                event_type,
                guild_id,
            )
        else:
            reason = "reembolso" if is_refund_revoke else event_type
            log.info(
                "Premium desactivado por Polar para guild %s (%s)", guild_id, reason
            )
    return web.json_response({"ok": True})


# ---------------- Server ----------------


def _new_session_storage() -> EncryptedCookieStorage:
    # Derivamos 32 bytes exactos desde SESSION_SECRET (cualquier longitud) para Fernet.
    key = hashlib.sha256(SESSION_SECRET.encode()).digest()
    return EncryptedCookieStorage(
        key,
        cookie_name="PURGITO_SESSION",
        # None = cookie atada al host que la emite (comportamiento clásico);
        # ".purgito.app" en producción para que www comparta sesión con el apex.
        domain=SESSION_COOKIE_DOMAIN,
        max_age=7 * 24 * 3600,
        httponly=True,
        samesite="Lax",
        secure=True,
    )


async def start_web_server(bot: commands.Bot) -> None:
    global _runner
    if _runner is not None:
        return
    app = web.Application(
        middlewares=[
            _observability_middleware,
            _security_headers_middleware,
            _cors_middleware,
            _csrf_origin_middleware,
            _error_middleware,
        ]
    )
    app["bot"] = bot
    # Sesión HTTP compartida para llamadas a la API de Discord, con timeout global.
    app["http"] = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=10))
    app.router.add_get("/health", _api_health)
    app.router.add_get("/health/ready", _api_health_ready)
    app.router.add_get("/health/details", _api_health_details)
    app.router.add_get("/metrics", _api_metrics)
    app.router.add_get("/internal/alerts", _api_internal_alerts)
    from studio.http import register as register_studio

    register_studio(app, _internal_gate)
    # Fuera del bloque DASHBOARD_ENABLED: Polar le pega sin sesión OAuth
    # y el premium debe poder activarse aunque la auth esté apagada.
    app.router.add_post("/webhooks/polar", _webhook_polar)
    # /es/estado es pública (sin login) y no es parte del dashboard: vive
    # fuera del bloque DASHBOARD_ENABLED por el mismo motivo que /health.
    app.router.add_get("/api/status", _api_status)
    app.router.add_get("/api/status/guild/{guild_id}", _api_status_guild)

    if DASHBOARD_ENABLED:
        setup_session(app, _new_session_storage())
        app.router.add_get("/auth/login", _auth_login)
        app.router.add_get("/auth/callback", _auth_callback)
        # POST, no GET: logout muta estado (revoke_session + session.invalidate).
        # SameSite=Lax deja pasar la cookie en una navegación GET top-level
        # (un link, `window.location=`, un meta-refresh) aunque venga de otro
        # origen -- una página maliciosa podía forzar el logout de una víctima
        # con solo redirigirla acá. El frontend dispara esto con fetch(POST),
        # no con un <a href> navegable -- ver landing/script.js.
        app.router.add_post("/auth/logout", _auth_logout)
        app.router.add_get("/auth/error", _auth_error)
        app.router.add_get("/api/me", _api_me)
        app.router.add_get("/api/me/guilds", _api_me_guilds)
        app.router.add_get("/api/me/billing", _api_me_billing)
        app.router.add_post("/api/me/billing/portal", _api_me_billing_portal)
        app.router.add_get("/api/me/privacy", _api_me_privacy_get)
        app.router.add_put("/api/me/privacy/exclusion", _api_me_privacy_exclusion_put)
        app.router.add_post("/api/me/privacy/requests", _api_me_privacy_requests_post)
        app.router.add_post("/api/me/privacy/rights", _api_me_privacy_rights_post)
        app.router.add_get("/api/me/privacy/export", _api_me_privacy_export_get)
        # Público (sin scope de guild): el editor de embeds lo pide antes de
        # saber en qué servidor va a pegar el contenido compartido.
        app.router.add_get("/api/embeds/share/{share_id}", _api_embeds_share_get)

        base = "/api/server/{guild_id}"
        app.router.add_get(f"{base}/channels", _api_channels)
        app.router.add_get(f"{base}/roles", _api_roles)
        app.router.add_get(f"{base}/emojis", _api_emojis)
        app.router.add_get(f"{base}/stats", _api_stats)
        app.router.add_get(f"{base}/stats/activity", _api_stats_activity)
        app.router.add_get(f"{base}/learning", _api_learning)
        app.router.add_get(f"{base}/tasks", _api_server_tasks_get)
        app.router.add_get(f"{base}/style", _api_style_get)
        app.router.add_put(f"{base}/style", _api_style_put)
        app.router.add_get(f"{base}/settings/chat", _api_chat_get)
        app.router.add_put(f"{base}/settings/chat", _api_chat_put)
        app.router.add_put(f"{base}/settings/chat/tunables", _api_chat_tunables_put)
        app.router.add_get(
            "/api/guilds/{guild_id}/channels/{channel_id}/settings",
            _api_channel_settings_get,
        )
        app.router.add_put(
            "/api/guilds/{guild_id}/channels/{channel_id}/settings",
            _api_channel_settings_put,
        )
        app.router.add_post(f"{base}/chat/playground", _api_chat_playground_post)
        app.router.add_get(f"{base}/settings/exempt-roles", _api_exempt_roles_get)
        app.router.add_post(f"{base}/settings/exempt-roles", _api_exempt_roles_post)
        app.router.add_delete(
            f"{base}/settings/exempt-roles/{{role_id}}", _api_exempt_roles_delete
        )
        app.router.add_get(f"{base}/settings/exempt-channels", _api_exempt_channels_get)
        app.router.add_post(
            f"{base}/settings/exempt-channels", _api_exempt_channels_post
        )
        app.router.add_delete(
            f"{base}/settings/exempt-channels/{{channel_id}}",
            _api_exempt_channels_delete,
        )
        app.router.add_get(
            f"{base}/settings/spontaneous-channels", _api_spontaneous_channels_get
        )
        app.router.add_post(
            f"{base}/settings/spontaneous-channels", _api_spontaneous_channels_post
        )
        app.router.add_delete(
            f"{base}/settings/spontaneous-channels/{{channel_id}}",
            _api_spontaneous_channels_delete,
        )
        app.router.add_get(
            f"{base}/settings/mention-channels", _api_mention_channels_get
        )
        app.router.add_post(
            f"{base}/settings/mention-channels", _api_mention_channels_post
        )
        app.router.add_delete(
            f"{base}/settings/mention-channels/{{channel_id}}",
            _api_mention_channels_delete,
        )
        app.router.add_get(f"{base}/settings/corpus", _api_corpus_get)
        app.router.add_post(f"{base}/settings/corpus", _api_corpus_post)
        app.router.add_delete(
            f"{base}/settings/corpus/{{channel_id}}", _api_corpus_delete
        )
        app.router.add_post(f"{base}/settings/corpus/amnesia", _api_corpus_amnesia_post)
        app.router.add_get(f"{base}/settings/excluded-users", _api_excluded_users_get)
        app.router.add_post(f"{base}/settings/excluded-users", _api_excluded_users_post)
        app.router.add_put(
            f"{base}/settings/excluded-users/{{user_id}}", _api_excluded_users_put
        )
        app.router.add_delete(
            f"{base}/settings/excluded-users/{{user_id}}",
            _api_excluded_users_delete,
        )
        app.router.add_get(f"{base}/members/search", _api_members_search)
        app.router.add_get(f"{base}/settings/reacciones", _api_reacciones_get)
        app.router.add_post(f"{base}/settings/reacciones", _api_reacciones_post)
        app.router.add_delete(
            f"{base}/settings/reacciones/{{reaction_id}}", _api_reacciones_delete
        )
        app.router.add_get(f"{base}/settings/frases", _api_frases_get)
        app.router.add_post(f"{base}/settings/frases", _api_frases_post)
        app.router.add_delete(
            f"{base}/settings/frases/{{frase_id}}", _api_frases_delete
        )
        app.router.add_patch(f"{base}/settings/frases/{{frase_id}}", _api_frases_patch)
        app.router.add_get(f"{base}/settings/frases/channels", _api_frase_channels_get)
        app.router.add_post(
            f"{base}/settings/frases/channels", _api_frase_channels_post
        )
        app.router.add_delete(
            f"{base}/settings/frases/channels/{{channel_id}}",
            _api_frase_channels_delete,
        )
        app.router.add_get(f"{base}/frases/packs", _api_frase_packs_get)
        app.router.add_post(f"{base}/frases/packs", _api_frase_packs_post)
        app.router.add_delete(
            f"{base}/frases/packs/{{pack_id}}", _api_frase_packs_delete
        )
        app.router.add_get(
            f"{base}/frases/packs/{{pack_id}}/channels",
            _api_frase_pack_channels_get,
        )
        app.router.add_post(
            f"{base}/frases/packs/{{pack_id}}/channels",
            _api_frase_pack_channels_post,
        )
        app.router.add_delete(
            f"{base}/frases/packs/{{pack_id}}/channels/{{channel_id}}",
            _api_frase_pack_channels_delete,
        )
        app.router.add_get(f"{base}/settings/triggers", _api_triggers_get)
        app.router.add_post(f"{base}/settings/triggers", _api_triggers_post)
        app.router.add_delete(
            f"{base}/settings/triggers/{{trigger_id}}", _api_triggers_delete
        )
        app.router.add_get(f"{base}/settings/updates", _api_updates_get)
        app.router.add_put(f"{base}/settings/updates", _api_updates_put)
        app.router.add_get(f"{base}/settings/prefix", _api_prefix_get)
        app.router.add_put(f"{base}/settings/prefix", _api_prefix_put)
        app.router.add_get(f"{base}/settings/manager-role", _api_manager_role_get)
        app.router.add_put(f"{base}/settings/manager-role", _api_manager_role_put)
        app.router.add_get(f"{base}/settings/gifs", _api_server_gifs_get)
        app.router.add_post(f"{base}/settings/gifs", _api_server_gifs_post)
        app.router.add_get(
            f"{base}/settings/gifs/senders", _api_server_gifs_senders_get
        )
        app.router.add_get(
            f"{base}/settings/gifs/by-user/{{user_id}}", _api_server_gifs_by_user_get
        )
        app.router.add_delete(
            f"{base}/settings/gifs/{{gif_id}}", _api_server_gifs_delete
        )
        app.router.add_post(f"{base}/settings/gifs/verify", _api_server_gifs_verify)
        app.router.add_get(
            f"{base}/settings/gifs/blocked", _api_server_gifs_blocked_get
        )
        app.router.add_delete(
            f"{base}/settings/gifs/blocked/{{key}}", _api_server_gifs_unblock
        )
        app.router.add_post(
            f"{base}/settings/gifs/{{gif_id}}/block", _api_server_gifs_block
        )
        app.router.add_get(f"{base}/youtube", _api_youtube_get)
        app.router.add_post(f"{base}/youtube", _api_youtube_post)
        app.router.add_delete(f"{base}/youtube/{{sub_id}}", _api_youtube_delete)
        app.router.add_patch(f"{base}/youtube/{{sub_id}}", _api_youtube_patch)
        app.router.add_get(f"{base}/twitch", _api_twitch_get)
        app.router.add_post(f"{base}/twitch", _api_twitch_post)
        app.router.add_delete(f"{base}/twitch/{{sub_id}}", _api_twitch_delete)
        app.router.add_patch(f"{base}/twitch/{{sub_id}}", _api_twitch_patch)
        app.router.add_get(f"{base}/rss", _api_rss_get)
        app.router.add_post(f"{base}/rss", _api_rss_post)
        app.router.add_delete(f"{base}/rss/{{sub_id}}", _api_rss_delete)
        app.router.add_patch(f"{base}/rss/{{sub_id}}", _api_rss_patch)
        app.router.add_post(f"{base}/embeds/send", _api_embeds_send)
        app.router.add_post(f"{base}/embeds/share", _api_embeds_share)
        app.router.add_post(f"{base}/embeds/schedule", _api_embeds_schedule)
        app.router.add_post(f"{base}/embeds/validate", _api_embeds_validate)
        app.router.add_post(f"{base}/embeds/upload", _api_embeds_upload)
        app.router.add_get(f"{base}/embeds/uploads", _api_embeds_uploads_get)
        app.router.add_post(f"{base}/embeds/resolve-gif", _api_embeds_resolve_gif)
        app.router.add_post(
            f"{base}/embeds/upload-file/{{filename}}", _api_layout_file_upload
        )
        app.router.add_get(f"{base}/embeds/templates", _api_embed_templates_get)
        app.router.add_post(f"{base}/embeds/templates", _api_embed_templates_post)
        app.router.add_put(
            f"{base}/embeds/templates/{{template_id}}", _api_embed_template_put
        )
        app.router.add_delete(
            f"{base}/embeds/templates/{{template_id}}", _api_embed_template_delete
        )
        app.router.add_get(f"{base}/anuncios", _api_anuncios_get)
        app.router.add_post(f"{base}/anuncios", _api_anuncios_post)
        app.router.add_get(f"{base}/anuncios/{{announcement_id}}", _api_anuncio_get)
        app.router.add_put(f"{base}/anuncios/{{announcement_id}}", _api_anuncio_put)
        app.router.add_delete(
            f"{base}/anuncios/{{announcement_id}}", _api_anuncio_delete
        )
        app.router.add_get(f"{base}/events", _api_server_events_get)
        app.router.add_get(f"{base}/events/{{event_type}}", _api_server_event_get)
        app.router.add_put(f"{base}/events/{{event_type}}", _api_server_event_put)
        app.router.add_post(
            f"{base}/events/{{event_type}}/test", _api_server_event_test
        )
        app.router.add_delete(f"{base}/events/{{event_type}}", _api_server_event_delete)
        app.router.add_get(f"{base}/premium", _api_premium_get)
        app.router.add_post(f"{base}/premium/checkout", _api_premium_checkout)
        app.router.add_get("/api/guilds/{guild_id}/audit", _api_audit_log_get)
        log.info("OAuth2 + API del dashboard habilitados")
    else:
        log.info("Auth deshabilitada: solo /health y el webhook de Polar")

    _runner = web.AppRunner(app)
    await _runner.setup()
    # 127.0.0.1, no 0.0.0.0: nginx es el único que le habla a este puerto
    # (proxy_pass http://127.0.0.1:8080 en los tres server blocks, ver
    # DEPLOY.md) -- escuchar en todas las interfaces lo dejaba alcanzable
    # directo desde internet si el firewall del droplet no lo tapaba,
    # saltándose Cloudflare y nginx por completo (rate limits por IP
    # incluidos, ver _client_ip más arriba).
    site = web.TCPSite(_runner, "127.0.0.1", WEB_PORT)
    await site.start()
    log.info("Web API iniciada en 127.0.0.1:%s", WEB_PORT)


async def stop_web_server() -> None:
    global _runner
    if _runner is not None:
        app = _runner.app
        if app is not None and "http" in app:
            await app["http"].close()
        await _runner.cleanup()
        _runner = None
