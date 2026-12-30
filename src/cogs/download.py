"""Comando "dl": descarga un video de Instagram, TikTok, Twitter/X o
Facebook y lo sube al mismo canal.

Se invoca con cualquiera de los dos prefijos que resuelve bot.py:get_prefix
-- el símbolo (custom por guild, default "!") o la palabra fija ("purgito
dl <link>", sin importar mayúsculas/minúsculas: bot.py:get_prefix devuelve
el prefijo con el casing exacto que escribió el usuario). Si el comando se
invoca sin link propio pero respondiendo a un mensaje, usa el link de ese
mensaje (_reply_target_url) -- así alcanza con "purgito dl" en respuesta a
un mensaje que ya tiene el video. De YouTube solo se aceptan Shorts
(youtube.com/shorts/<id>, ver _is_youtube_short_url): son clips cortos que
entran bien en el tope de tamaño. Los videos normales siguen afuera --
YouTube bloquea activamente la descarga por fuera del navegador
(throttling, a veces pide cookies de sesión) y uno largo no entra en
Discord de todos modos.

Si yt-dlp no logra bajar un link y hay una instancia propia de cobalt
configurada (COBALT_API_URL), se prueba ahí como respaldo (cobalt.py). Sin esa
variable el comando funciona igual, solo con yt-dlp. La allowlist de abajo
rige para los dos: cobalt nunca recibe un host que yt-dlp no podría recibir.

Nada de SSRF nuevo acá pese a que yt-dlp termina haciendo requests de red a
partir de un link que manda el usuario: a diferencia de r2.py (que sí
resuelve y filtra IPs porque acepta CUALQUIER URL de imagen), acá el host
tiene que estar en _ALLOWED_HOSTS antes de llamar a yt-dlp -- no hay forma
de apuntarlo a una IP interna. Por eso "t.co" NO está en la lista aunque
sea de Twitter: es un acortador de propósito general (cualquiera puede
tuitear un link a cualquier sitio), así que permitirlo reabriría el mismo
hueco que esta allowlist existe para cerrar.
"""

import contextvars
import logging
import os
import re
import shutil
import tempfile
import time
from urllib.parse import urlparse

import discord
import yt_dlp
from discord import app_commands
from discord.ext import commands, tasks

import cobalt
import executors
import perf_probes
import r2
from config import env_int
from db import DEFAULT_COMMAND_PREFIX, get_guild_prefix
from i18n import context_locale, t
from sent_by import reply_with_file, sent_by_credit

log = logging.getLogger(__name__)

# Tope duro además de guild.filesize_limit (que ya depende del nivel de boost
# del server): sin esto, un guild boosteado nivel 3 (100MB) podría hacer que
# el proceso descargue videos larguísimos innecesariamente.
MAX_DL_VIDEO_BYTES = env_int("MAX_DL_VIDEO_BYTES", 100 * 1024 * 1024)
# Premium: lo que no cabe en Discord se entrega como enlace temporal de R2.
MAX_DL_VIDEO_BYTES_PREMIUM = env_int("MAX_DL_VIDEO_BYTES_PREMIUM", 250 * 1024 * 1024)

# Dominios base: el chequeo de host también acepta cualquier subdominio
# (".instagram.com", "vm.tiktok.com", etc.) -- ver _is_supported_url.
# fb.watch es el dominio corto que usa Facebook específicamente para
# compartir videos (no es un acortador genérico como t.co: no shortea
# links a otros sitios), así que no tiene el mismo problema que descartó
# a t.co.
_ALLOWED_HOSTS = {
    "instagram.com",
    "instagr.am",
    "tiktok.com",
    "twitter.com",
    "x.com",
    "facebook.com",
    "fb.watch",
}
_URL_RE = re.compile(r"https?://\S+")
_DL_COOLDOWN_SECONDS = 20


class DownloadFailed(Exception):
    """El link es válido pero yt-dlp no pudo bajar el video (privado, borrado,
    o el sitio cambió algo de su lado)."""


class DownloadTooLarge(Exception):
    def __init__(self, max_bytes: int):
        self.max_bytes = max_bytes


class NoVideoInPost(Exception):
    """El link es válido y el post existe, pero no tiene video (es una foto,
    o un carrusel sin ningún video adentro) -- yt-dlp lo distingue de
    DownloadFailed con su propio mensaje ("There is no video in this post",
    "No video could be found in this tweet", etc., ver _is_no_video_error)."""


_YOUTUBE_HOSTS = {"youtube.com", "www.youtube.com", "m.youtube.com"}
_SHORTS_PATH_RE = re.compile(r"^/shorts/[\w-]+/?$")


def _is_youtube_short_url(url: str) -> bool:
    """Solo youtube.com/shorts/<id>: youtu.be y /watch no dicen si el video
    es corto, así que quedan afuera. Host exacto (no subdominios
    arbitrarios) porque no hay otro sitio que justifique aceptarlos."""
    try:
        parsed = urlparse(url)
        host = (parsed.hostname or "").lower()
    except ValueError:
        return False
    return host in _YOUTUBE_HOSTS and bool(_SHORTS_PATH_RE.match(parsed.path))


def _is_supported_url(url: str) -> bool:
    try:
        host = (urlparse(url).hostname or "").lower()
    except ValueError:
        return False
    if not host:
        return False
    if _is_youtube_short_url(url):
        return True
    return host in _ALLOWED_HOSTS or any(
        host.endswith(f".{allowed}") for allowed in _ALLOWED_HOSTS
    )


_TWITTER_HOSTS = {"twitter.com", "x.com"}


def _is_twitter_url(url: str) -> bool:
    try:
        host = (urlparse(url).hostname or "").lower()
    except ValueError:
        return False
    return host in _TWITTER_HOSTS or any(host.endswith(f".{h}") for h in _TWITTER_HOSTS)


def _is_no_video_error(e: Exception) -> bool:
    """Distingue el caso "el post existe pero no tiene video" del resto de
    DownloadError -- yt-dlp usa ese mismo giro ("no video...") en varios
    extractores (Instagram: "There is no video in this post", Twitter/X:
    "No video could be found in this tweet") cuando el post es una foto o un
    carrusel sin ningún video adentro."""
    return "no video" in str(e).lower()


# Con las sondas `dl` activas, `dl()` pone aquí un dict que el hilo de yt-dlp
# rellena con marcas de tiempo (solo floats: sin URLs ni nombres de archivo).
_DL_TIMINGS: contextvars.ContextVar = contextvars.ContextVar("dl_timings", default=None)


def _progress_hook(timings: dict):
    def hook(d: dict) -> None:
        now = time.perf_counter()
        status = d.get("status")
        if status == "downloading":
            timings.setdefault("first_bytes", now)
        elif status == "finished":
            timings["finished"] = now

    return hook


def _attempt_download(
    url: str, max_bytes: int, extra_opts: dict | None = None
) -> tuple[str, dict]:
    """Un intento de descarga. Devuelve (ruta del archivo, info de yt-dlp);
    si falla, borra su propio tmp_dir antes de propagar la excepción (el
    caller solo tiene que limpiar tmp_dir en el camino feliz)."""
    tmp_dir = tempfile.mkdtemp(prefix="purgito_dl_")
    ydl_opts = {
        "outtmpl": os.path.join(tmp_dir, "%(id)s.%(ext)s"),
        # "best" a secas: un solo archivo progresivo, sin mergear video+audio
        # por separado -- así no hace falta ffmpeg instalado en el server.
        "format": "best",
        "noplaylist": True,
        "quiet": True,
        "no_warnings": True,
        "restrictfilenames": True,
        "max_filesize": max_bytes,
        "socket_timeout": 20,
        "retries": 2,
        **(extra_opts or {}),
    }
    timings = _DL_TIMINGS.get()
    if timings is not None:
        ydl_opts["progress_hooks"] = [_progress_hook(timings)]
    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(url, download=True)
            return ydl.prepare_filename(info), info
    except Exception:
        shutil.rmtree(tmp_dir, ignore_errors=True)
        raise


def _download_video(url: str, max_bytes: int) -> tuple[str, bool]:
    """Bloqueante -- se corre en un thread aparte. Devuelve (ruta del
    archivo descargado, si el sitio de origen lo marca como contenido
    sensible/+18); el caller es responsable de borrar el directorio temporal
    entero (no solo el archivo) cuando termine.

    Primero yt-dlp. Si falla de forma genérica (DownloadFailed) y hay una
    instancia de cobalt configurada, la prueba como respaldo (ver
    cobalt.py). DownloadTooLarge no la prueba (se corta antes de bajar nada) y
    NoVideoInPost tampoco, salvo en X, donde yt-dlp dice "no hay video" aun
    con tuits que lo tienen. Cobalt no informa si el contenido es
    sensible, así que un video que llega por ahí nunca queda marcado y se
    sube en cualquier canal."""
    try:
        return _download_video_ytdlp(url, max_bytes)
    except (DownloadFailed, NoVideoInPost) as e:
        # El "No video could be found in this tweet" de yt-dlp sale también con
        # tuits que SÍ tienen video (su extractor de X falla y lo reporta así),
        # así que en X no es una respuesta definitiva: cobalt decide. En el
        # resto de los sitios sigue siéndolo.
        if isinstance(e, NoVideoInPost) and not _is_twitter_url(url):
            raise
        if not cobalt.configured():
            raise
        log.info(
            "yt-dlp falló con un link de %s, probando con cobalt",
            urlparse(url).hostname,
        )
        try:
            return cobalt.download_video(url, max_bytes), False
        except cobalt.CobaltTooLarge as e:
            raise DownloadTooLarge(max_bytes) from e
        except cobalt.CobaltNoVideo as e:
            raise NoVideoInPost(str(e)) from e
        except cobalt.CobaltError as e:
            log.info("cobalt tampoco pudo bajar el video: %s", e)
            raise DownloadFailed(str(e)) from e


def _download_video_ytdlp(url: str, max_bytes: int) -> tuple[str, bool]:
    """La descarga con yt-dlp, con el reintento por syndication de X. Mismo
    contrato que _download_video."""
    try:
        path, info = _attempt_download(url, max_bytes)
    except yt_dlp.utils.DownloadError as e:
        if "max-filesize" in str(e).lower():
            raise DownloadTooLarge(max_bytes) from e
        if _is_no_video_error(e):
            raise NoVideoInPost(str(e)) from e
        if not _is_twitter_url(url):
            raise DownloadFailed(str(e)) from e
        # Sin cookies de una cuenta logueada, yt-dlp pega por default a la
        # API graphql con un guest token -- y esa API le exige login a
        # cualquier tuit que X marque como sensible ("NSFW tweet requires
        # authentication"), aunque el tuit sea público y cualquiera pueda
        # verlo en el navegador. El endpoint de syndication
        # (cdn.syndication.twimg.com) es el que usa el embed/widget público
        # de Twitter: no tiene ese gate ni pide cuenta, a costa de menos
        # metadata. Reintentamos ahí antes de darlo por perdido -- el tuit
        # sigue viniendo marcado sensible en el info que devuelve (ver
        # age_limit abajo), simplemente ya no hace falta login para leerlo.
        try:
            path, info = _attempt_download(
                url,
                max_bytes,
                {"extractor_args": {"twitter": {"api": ["syndication"]}}},
            )
        except yt_dlp.utils.DownloadError as e2:
            if "max-filesize" in str(e2).lower():
                raise DownloadTooLarge(max_bytes) from e2
            if _is_no_video_error(e2):
                raise NoVideoInPost(str(e2)) from e2
            raise DownloadFailed(str(e2)) from e2
        except Exception as e2:
            raise DownloadFailed(str(e2)) from e2
    except Exception as e:
        raise DownloadFailed(str(e)) from e

    tmp_dir = os.path.dirname(path)
    if not os.path.exists(path) or os.path.getsize(path) == 0:
        shutil.rmtree(tmp_dir, ignore_errors=True)
        raise DownloadFailed("archivo vacío o no generado")

    if os.path.getsize(path) > max_bytes:
        shutil.rmtree(tmp_dir, ignore_errors=True)
        raise DownloadTooLarge(max_bytes)

    # age_limit es el campo estándar de yt-dlp para esto (no es cosa de
    # Twitter/X: Instagram y TikTok también lo completan cuando corresponde).
    is_sensitive = bool(info.get("age_limit"))
    return path, is_sensitive


async def _resolve_reference(ctx: commands.Context) -> discord.Message | None:
    """Resuelve el mensaje al que responde ctx, si lo hay. `resolved` ya
    viene poblado en la mayoría de los casos (Discord lo manda junto con el
    mensaje de reply), pero si no -- mensaje viejo fuera de caché -- se busca
    con un fetch aparte. Compartido con cogs/imagefx.py: "purgito dl" y
    "purgito gif" necesitan lo mismo (adjunto/link/embed del mensaje
    respondido)."""
    reference = ctx.message.reference
    if reference is None:
        return None
    resolved = reference.resolved
    if isinstance(resolved, discord.DeletedReferencedMessage):
        return None
    if resolved is None:
        if reference.message_id is None:
            return None
        try:
            resolved = await ctx.channel.fetch_message(reference.message_id)
        except discord.HTTPException:
            return None
    return resolved


async def _reply_target_url(ctx: commands.Context) -> str | None:
    """Si el comando se invocó sin link propio pero respondiendo a un
    mensaje, busca un link ahí -- así "purgito dl" alcanza como respuesta a
    un mensaje con un video, sin tener que repetir la URL.

    Además del texto plano, revisa los embeds del mensaje: bots que postean
    un preview del video (ej. NotSoBot) suelen mandarlo como embed puro, sin
    el link en el texto -- Embed.url es la página de origen en ese caso."""
    resolved = await _resolve_reference(ctx)
    if resolved is None:
        return None
    match = _URL_RE.search(resolved.content or "")
    if match:
        return match.group(0)
    for embed in resolved.embeds:
        if embed.url:
            return embed.url
    return None


def _embed_video_url(message: discord.Message) -> str | None:
    """Busca una URL de video directa en los embeds de un mensaje. A
    diferencia de Embed.url (la página de origen, lo que usa
    _reply_target_url), esto es el archivo reproducible en sí: bots que
    postean su propio resultado (ej. NotSoBot) o un GIF de Tenor/Giphy
    (embeds tipo "gifv") lo exponen en Embed.video, no como adjunto ni
    como link en el texto. getattr en vez de embed.video directo: un
    discord.Embed real siempre tiene el atributo (un EmbedProxy vacío si no
    hay video), pero no vale la pena exigirlo de cualquier objeto que
    llegue acá."""
    for embed in message.embeds:
        video = getattr(embed, "video", None)
        if video and video.url:
            return video.url
    return None


def _embed_image_url(message: discord.Message) -> str | None:
    """Igual que _embed_video_url pero para una imagen estática: Embed.image
    en vez de Embed.video -- mismo caso (otro bot postea su resultado
    directo en el embed), pero cuando lo que posteó es una imagen, no un
    video. Usado por "purgito gif" cuando no hay ningún video para
    convertir (ver _resolve_gif_source_image_bytes en cogs/imagefx.py)."""
    for embed in message.embeds:
        image = getattr(embed, "image", None)
        if image and image.url:
            return image.url
    return None


# Hosts desde los que "purgito gif" puede bajar un video o imagen EMBEBIDOS
# (Embed.video / Embed.image) como archivo directo, sin pasar por yt-dlp: el
# CDN propio de Discord, donde termina viviendo cualquier adjunto o
# resultado que otro bot ya subió (ej. NotSoBot reposteando su propio
# resultado). A diferencia de _ALLOWED_HOSTS (páginas que yt-dlp sabe
# scrapear), esto son hosts que ya sirven el archivo resuelto -- no hace
# falta (ni tiene sentido) pasarlos por yt-dlp.
_DIRECT_MEDIA_HOSTS = ("cdn.discordapp.com", "media.discordapp.net")


def _is_direct_media_host(url: str) -> bool:
    try:
        host = (urlparse(url).hostname or "").lower()
    except ValueError:
        return False
    if not host:
        return False
    return host in _DIRECT_MEDIA_HOSTS or host.endswith(
        tuple(f".{h}" for h in _DIRECT_MEDIA_HOSTS)
    )


async def _fetch_direct_media_bytes(
    url: str, max_bytes: int, timeout: float = 15.0
) -> bytes | None:
    """Descarga bytes de un archivo directo (video o imagen, no una página)
    desde un host de confianza (_is_direct_media_host), protegido contra
    SSRF vía r2.fetch_public_url -- mismo mecanismo que fetch_gif_bytes en
    cogs/gifs.py. None si el host no es de confianza, la descarga falla, o
    supera max_bytes (mismo criterio "no distinguir el motivo" que ya usa
    fetch_gif_bytes: el caller solo necesita saber si hay bytes o no)."""
    if not _is_direct_media_host(url):
        return None

    def _download():
        import requests

        try:
            resp = r2.fetch_public_url(
                requests.get,
                url,
                headers={"User-Agent": "Mozilla/5.0 (compatible; bot)"},
                timeout=timeout,
                stream=True,
            )
            if resp.status_code != 200:
                resp.close()
                return None
            cl = resp.headers.get("Content-Length")
            if cl and int(cl) > max_bytes:
                resp.close()
                return None
            chunks = []
            total = 0
            for chunk in resp.iter_content(chunk_size=262144):
                total += len(chunk)
                if total > max_bytes:
                    resp.close()
                    return None
                chunks.append(chunk)
            resp.close()
            return b"".join(chunks)
        except Exception:
            log.debug("Fallo descargando archivo directo de %s", url, exc_info=True)
            return None

    return await executors.run("ytdlp", "dl.direct_media", _download)


def _discord_upload_limit(ctx: commands.Context) -> int:
    """Lo máximo que Discord acepta como adjunto en esta respuesta."""
    limits = []
    if ctx.guild is not None:
        limits.append(ctx.guild.filesize_limit)
    if ctx.interaction is not None:
        # En MDs, grupos e instalaciones personales no hay boosts que mirar.
        limits.append(getattr(ctx.interaction, "filesize_limit", 0))
    return max(limits, default=0) or discord.utils.DEFAULT_FILE_SIZE_LIMIT_BYTES


def _download_limit(guild_id: int | None, upload_limit: int) -> int:
    """Hasta cuánto se descarga. Gratis: lo que quepa en Discord. Premium: más,
    si hay dónde dejar lo que no quepa."""
    from cogs.premium import is_premium_guild

    free = min(MAX_DL_VIDEO_BYTES, upload_limit)
    if is_premium_guild(guild_id) and r2.temp_available():
        return max(free, MAX_DL_VIDEO_BYTES_PREMIUM)
    return free


async def _reply_with_link(ctx: commands.Context, locale: str, path: str) -> None:
    url = await executors.run("r2", "dl.temp_upload", r2.upload_temp_file_sync, path)
    if url is None:
        await ctx.reply(t("download.dl.link_failed", locale))
        return
    text = t(
        "download.dl.link",
        locale,
        url=url,
        hours=r2.TEMP_FILE_TTL_SECONDS // 3600,
    )
    kwargs: dict = {}
    if ctx.interaction is None and ctx.guild is not None:
        credit = sent_by_credit(locale, ctx.author)
        text = f"{credit['content']}\n{text}"
        kwargs["allowed_mentions"] = credit["allowed_mentions"]
    await ctx.reply(text, **kwargs)


class Download(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    async def cog_load(self) -> None:
        if r2.temp_available():
            self.expire_temp_files.start()

    async def cog_unload(self) -> None:
        self.expire_temp_files.cancel()

    @tasks.loop(hours=1)
    async def expire_temp_files(self) -> None:
        try:
            removed = await executors.run(
                "r2", "dl.temp_expire", r2.delete_expired_temp_files_sync
            )
            if removed:
                log.info("Archivos temporales de dl borrados: %s", removed)
        except Exception:
            log.exception("Error borrando archivos temporales de dl")

    # hybrid_command (no @commands.command) para que "dl" también exista como
    # /dl -- necesario para usarlo fuera de un servidor. Un bot "normal" ya no
    # puede unirse a un Group DM para leer sus mensajes (Discord lo restringe
    # hace años salvo whitelist especial), así que "purgito dl"/"!dl" nunca
    # van a andar ahí: la única puerta es un slash command con installation
    # type "user" y context "private channel" (allowed_installs/
    # allowed_contexts abajo), que sí llega a cualquier DM o Group DM donde
    # el usuario haya instalado la app. El resto del comando no necesita
    # cambios: ya usa "ctx.guild is not None" antes de tocar cualquier cosa
    # específica de servidor (ver max_bytes abajo).
    @commands.hybrid_command(
        name="dl",
        description="Descarga un video de Instagram, TikTok, X, Facebook o un Short de YouTube.",
    )
    @app_commands.describe(
        url="Link del video (Instagram, TikTok, X/Twitter, Facebook o YouTube Shorts)."
    )
    @app_commands.allowed_installs(guilds=True, users=True)
    @app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
    @commands.cooldown(1, _DL_COOLDOWN_SECONDS, commands.BucketType.user)
    @commands.max_concurrency(1, per=commands.BucketType.guild, wait=False)
    async def dl(self, ctx: commands.Context, *, url: str | None = None):
        locale = await context_locale(ctx)
        match = _URL_RE.search(url or "")
        link = match.group(0) if match else await _reply_target_url(ctx)
        if not link:
            prefix = DEFAULT_COMMAND_PREFIX
            if ctx.guild:
                prefix = await get_guild_prefix(ctx.guild.id) or DEFAULT_COMMAND_PREFIX
            await ctx.reply(t("download.dl.missing_url", locale, prefix=prefix))
            return
        if not _is_supported_url(link):
            await ctx.reply(t("download.dl.unsupported_site", locale))
            return

        upload_limit = _discord_upload_limit(ctx)
        max_bytes = _download_limit(ctx.guild.id if ctx.guild else None, upload_limit)

        tmp_dir = None
        timings: dict | None = {} if perf_probes.enabled("dl") else None
        async with ctx.typing():
            t_start = time.perf_counter()
            token = _DL_TIMINGS.set(timings)
            try:
                path, is_sensitive = await executors.run(
                    "ytdlp", "dl.thread", _download_video, link, max_bytes
                )
                tmp_dir = os.path.dirname(path)
                perf_probes.count("dl.result", "ok")
            except DownloadTooLarge as e:
                perf_probes.count("dl.result", "too_large")
                await ctx.reply(
                    t("download.dl.too_large", locale, mb=e.max_bytes // (1024 * 1024))
                )
                return
            except NoVideoInPost:
                perf_probes.count("dl.result", "no_video")
                await ctx.reply(t("download.dl.no_video_in_post", locale))
                return
            except DownloadFailed:
                perf_probes.count("dl.result", "failed")
                await ctx.reply(t("download.dl.failed", locale))
                return
            finally:
                _DL_TIMINGS.reset(token)
                if timings is not None:
                    total_ms = (time.perf_counter() - t_start) * 1000
                    perf_probes.observe("dl.total", total_ms)
                    first = timings.get("first_bytes")
                    if first is not None:
                        perf_probes.observe("dl.extract", (first - t_start) * 1000)
                        end = timings.get("finished", first)
                        perf_probes.observe("dl.download", (end - first) * 1000)

        try:
            channel_is_nsfw = getattr(ctx.channel, "is_nsfw", lambda: False)()
            if is_sensitive and not channel_is_nsfw:
                await ctx.reply(t("download.dl.nsfw_channel_required", locale))
                return
            if path and os.path.exists(path):
                perf_probes.observe_kib("dl.size", os.path.getsize(path))
            with perf_probes.stage("dl.deliver"):
                if os.path.getsize(path) > upload_limit:
                    await _reply_with_link(ctx, locale, path)
                else:
                    await reply_with_file(ctx, locale, discord.File(path))
        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)

    @dl.error
    async def dl_error(self, ctx: commands.Context, error: Exception):
        locale = await context_locale(ctx)
        if isinstance(error, commands.CommandOnCooldown):
            await ctx.reply(
                t("general.error.cooldown", locale, seconds=round(error.retry_after))
            )
            return
        if isinstance(error, commands.MaxConcurrencyReached):
            await ctx.reply(t("download.dl.busy", locale))
            return
        log.error("Error en !dl", exc_info=error)
        await ctx.reply(t("general.error.generic", locale))


async def setup(bot: commands.Bot):
    await bot.add_cog(Download(bot))
