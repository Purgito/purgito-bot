"""Comando "dl" (cogs/download.py): descarga de un video de Instagram,
TikTok, Twitter/X o Facebook y lo sube al canal. Mockea _download_video por completo
-- nada de red real ni yt-dlp de verdad. Cubre la validación de dominio
(la allowlist, incluyendo que "t.co" quede afuera a propósito), los tres
casos de error, y el camino feliz (manda el archivo y limpia el tmp dir).

Mismo patrón que test_mis_datos.py / test_borrar_mis_datos.py: se llama
directo a Cog.dl.callback(cog, ctx, ...) para saltear los decoradores de
cooldown/max_concurrency de discord.py.
"""

import asyncio
import os
import shutil
import tempfile
from types import SimpleNamespace

import discord
import pytest
import yt_dlp

import cobalt
import cogs.download as download_mod
import i18n
import r2
from cogs.download import (
    Download,
    DownloadFailed,
    DownloadTooLarge,
    NoVideoInPost,
    _is_supported_url,
)


class _FakeTyping:
    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


class FakeContext:
    def __init__(
        self,
        guild_filesize_limit=25 * 1024 * 1024,
        guild_id=1,
        channel_is_nsfw=False,
        reference=None,
        interaction=None,
    ):
        # guild_id=None simula un DM con el bot (ctx.guild es None ahí).
        self.guild = (
            SimpleNamespace(id=guild_id, filesize_limit=guild_filesize_limit)
            if guild_id is not None
            else None
        )
        self.author = SimpleNamespace(id=42, mention="<@42>")
        # None = invocado por prefijo ("!dl", "purgito dl"); cualquier otra
        # cosa = invocado como /dl (ctx.interaction).
        self.interaction = interaction
        self.channel = SimpleNamespace(
            is_nsfw=lambda: channel_is_nsfw, fetch_message=self._fetch_message
        )
        self.message = SimpleNamespace(reference=reference)
        self.replies: list[str] = []
        self.reply_files: list = []
        self.reply_kwargs: list[dict] = []
        self._fetch_message_result = None

    async def reply(self, content=None, *, file=None, **kwargs):
        if content is not None:
            self.replies.append(content)
        if file is not None:
            self.reply_files.append(file)
        self.reply_kwargs.append(kwargs)

    async def _fetch_message(self, message_id):
        if self._fetch_message_result is None:
            raise discord.NotFound(SimpleNamespace(status=404, reason="Not Found"), "")
        return self._fetch_message_result

    def typing(self):
        return _FakeTyping()


@pytest.fixture(autouse=True)
def fake_locale(monkeypatch):
    async def fake_context_locale(ctx):
        return "es"

    monkeypatch.setattr(download_mod, "context_locale", fake_context_locale)


@pytest.fixture(autouse=True)
def fake_prefix(monkeypatch):
    async def fake_get_guild_prefix(guild_id):
        return None

    monkeypatch.setattr(download_mod, "get_guild_prefix", fake_get_guild_prefix)


@pytest.fixture(autouse=True)
def cobalt_apagado(monkeypatch):
    # Importar config ejecuta load_dotenv: sin esto, quien corra los tests con
    # COBALT_API_URL en su .env mandaría las descargas fallidas a su instancia.
    monkeypatch.setattr(cobalt, "COBALT_API_URL", "")


def _cog():
    return Download(SimpleNamespace())


def _fake_download_factory(seen=None, is_sensitive=False):
    """Fabrica un _download_video falso que crea un archivo temporal real
    (para que discord.File(path) funcione sin mockear discord) y anota los
    argumentos con los que se lo llamó."""

    def fake(url, max_bytes):
        if seen is not None:
            seen["url"] = url
            seen["max_bytes"] = max_bytes
        tmp_dir = tempfile.mkdtemp(prefix="purgito_dl_test_")
        path = os.path.join(tmp_dir, "video.mp4")
        with open(path, "wb") as f:
            f.write(b"fake-mp4-bytes")
        return path, is_sensitive

    return fake


# ── _is_supported_url ────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "url",
    [
        "https://instagram.com/reel/abc123",
        "https://www.instagram.com/reel/abc123",
        "https://instagr.am/p/xyz",
        "http://m.instagram.com/p/xyz",
        "https://tiktok.com/@user/video/123",
        "https://www.tiktok.com/@user/video/123",
        "https://vm.tiktok.com/abc123",
        "https://twitter.com/user/status/123",
        "https://x.com/user/status/123",
        "https://mobile.twitter.com/user/status/123",
        "https://facebook.com/user/videos/123",
        "https://www.facebook.com/user/videos/123",
        "https://fb.watch/abc123",
        "https://youtube.com/shorts/abc-_123",
        "https://www.youtube.com/shorts/abc123?feature=share",
        "https://m.youtube.com/shorts/abc123/",
    ],
)
def test_is_supported_url_acepta_hosts_validos(url):
    assert _is_supported_url(url)


@pytest.mark.parametrize(
    "url",
    [
        "https://youtube.com/watch?v=abc",
        "https://youtu.be/abc",
        "https://youtube.com/shorts/",
        "https://youtube.com/shorts/abc/extra",
        "https://evil.com/shorts/abc",
        "https://youtube.com.evil.com/shorts/abc",
        "https://evil.com/instagram.com",
        "https://instagram.com.evil.com/reel/abc",
        # t.co es un acortador genérico de Twitter (cualquier link tuiteado
        # pasa por ahí, no solo contenido de Twitter) -- queda afuera a
        # propósito, ver el docstring del módulo.
        "https://t.co/abc123",
        "not-a-url",
        "",
    ],
)
def test_is_supported_url_rechaza_todo_lo_demas(url):
    assert not _is_supported_url(url)


# ── comando dl ────────────────────────────────────────────────────────────────


def test_dl_sin_link_responde_con_instrucciones():
    cog = _cog()
    ctx = FakeContext()

    asyncio.run(cog.dl.callback(cog, ctx, url=None))

    assert len(ctx.replies) == 1
    assert ctx.reply_files == []


def test_dl_sin_link_usa_el_prefix_custom_del_guild(monkeypatch):
    async def fake_get_guild_prefix(guild_id):
        return "$"

    monkeypatch.setattr(download_mod, "get_guild_prefix", fake_get_guild_prefix)
    cog = _cog()
    ctx = FakeContext()

    asyncio.run(cog.dl.callback(cog, ctx, url=None))

    assert "$dl" in ctx.replies[0]
    assert "!dl" not in ctx.replies[0]


# ── comando dl: link tomado del mensaje al que se responde ────────────────────


def test_dl_sin_link_propio_usa_el_link_del_mensaje_respondido(monkeypatch):
    """ "purgito dl" (sin link) como respuesta a un mensaje que tiene uno --
    caso de uso típico: alguien manda un link y minutos después otra persona
    responde con "purgito dl"."""
    cog = _cog()
    referenced = SimpleNamespace(
        content="mira esto https://instagram.com/reel/xyz", embeds=[]
    )
    ctx = FakeContext(reference=SimpleNamespace(resolved=referenced, message_id=1))
    seen: dict = {}
    monkeypatch.setattr(download_mod, "_download_video", _fake_download_factory(seen))

    asyncio.run(cog.dl.callback(cog, ctx, url=None))

    assert seen["url"] == "https://instagram.com/reel/xyz"
    assert len(ctx.reply_files) == 1


def test_dl_prioriza_el_link_propio_sobre_el_del_mensaje_respondido(monkeypatch):
    cog = _cog()
    referenced = SimpleNamespace(
        content="https://instagram.com/reel/del-otro-mensaje", embeds=[]
    )
    ctx = FakeContext(reference=SimpleNamespace(resolved=referenced, message_id=1))
    seen: dict = {}
    monkeypatch.setattr(download_mod, "_download_video", _fake_download_factory(seen))

    asyncio.run(cog.dl.callback(cog, ctx, url="https://x.com/user/status/123"))

    assert seen["url"] == "https://x.com/user/status/123"


def test_dl_sin_link_ni_en_el_mensaje_respondido_responde_con_instrucciones():
    cog = _cog()
    referenced = SimpleNamespace(content="che mira esto", embeds=[])
    ctx = FakeContext(reference=SimpleNamespace(resolved=referenced, message_id=1))

    asyncio.run(cog.dl.callback(cog, ctx, url=None))

    assert len(ctx.replies) == 1
    assert ctx.reply_files == []


def test_dl_ignora_el_mensaje_respondido_si_fue_borrado():
    cog = _cog()
    ctx = FakeContext(
        reference=SimpleNamespace(
            resolved=discord.DeletedReferencedMessage(SimpleNamespace()), message_id=1
        )
    )

    asyncio.run(cog.dl.callback(cog, ctx, url=None))

    assert len(ctx.replies) == 1
    assert ctx.reply_files == []


def test_dl_busca_el_mensaje_respondido_con_fetch_si_no_esta_en_cache(monkeypatch):
    """resolved=None pasa cuando el mensaje original no está en la caché de
    discord.py (por ejemplo, muy viejo) -- hay que ir a buscarlo con un
    fetch aparte."""
    cog = _cog()
    ctx = FakeContext(reference=SimpleNamespace(resolved=None, message_id=42))
    ctx._fetch_message_result = SimpleNamespace(
        content="https://tiktok.com/@user/video/123", embeds=[]
    )
    seen: dict = {}
    monkeypatch.setattr(download_mod, "_download_video", _fake_download_factory(seen))

    asyncio.run(cog.dl.callback(cog, ctx, url=None))

    assert seen["url"] == "https://tiktok.com/@user/video/123"


def test_dl_sin_link_en_el_texto_usa_la_url_del_embed_del_mensaje_respondido(
    monkeypatch,
):
    """Bots que postean un preview del video (ej. NotSoBot) suelen mandarlo
    como embed puro, sin el link en el texto del mensaje -- Embed.url tiene
    la página de origen en ese caso."""
    cog = _cog()
    referenced = SimpleNamespace(
        content="",
        embeds=[SimpleNamespace(url="https://tiktok.com/@user/video/123")],
    )
    ctx = FakeContext(reference=SimpleNamespace(resolved=referenced, message_id=1))
    seen: dict = {}
    monkeypatch.setattr(download_mod, "_download_video", _fake_download_factory(seen))

    asyncio.run(cog.dl.callback(cog, ctx, url=None))

    assert seen["url"] == "https://tiktok.com/@user/video/123"


def test_dl_prioriza_el_link_del_texto_sobre_el_del_embed(monkeypatch):
    cog = _cog()
    referenced = SimpleNamespace(
        content="https://instagram.com/reel/del-texto",
        embeds=[SimpleNamespace(url="https://tiktok.com/@user/video/del-embed")],
    )
    ctx = FakeContext(reference=SimpleNamespace(resolved=referenced, message_id=1))
    seen: dict = {}
    monkeypatch.setattr(download_mod, "_download_video", _fake_download_factory(seen))

    asyncio.run(cog.dl.callback(cog, ctx, url=None))

    assert seen["url"] == "https://instagram.com/reel/del-texto"


def test_dl_ignora_embed_sin_url():
    cog = _cog()
    referenced = SimpleNamespace(content="", embeds=[SimpleNamespace(url=None)])
    ctx = FakeContext(reference=SimpleNamespace(resolved=referenced, message_id=1))

    asyncio.run(cog.dl.callback(cog, ctx, url=None))

    assert len(ctx.replies) == 1
    assert ctx.reply_files == []


def test_dl_rechaza_link_de_sitio_no_soportado():
    cog = _cog()
    ctx = FakeContext()

    asyncio.run(cog.dl.callback(cog, ctx, url="https://youtube.com/watch?v=abc"))

    assert len(ctx.replies) == 1
    assert ctx.reply_files == []


def test_dl_extrae_el_link_de_un_mensaje_con_texto_alrededor(monkeypatch):
    cog = _cog()
    ctx = FakeContext()
    seen: dict = {}
    monkeypatch.setattr(download_mod, "_download_video", _fake_download_factory(seen))

    asyncio.run(
        cog.dl.callback(
            cog, ctx, url="mira este reel https://instagram.com/reel/xyz che"
        )
    )

    assert seen["url"] == "https://instagram.com/reel/xyz"
    assert len(ctx.reply_files) == 1


def test_dl_respeta_el_filesize_limit_del_guild(monkeypatch):
    cog = _cog()
    ctx = FakeContext(guild_filesize_limit=5 * 1024 * 1024)
    seen: dict = {}
    monkeypatch.setattr(download_mod, "_download_video", _fake_download_factory(seen))

    asyncio.run(cog.dl.callback(cog, ctx, url="https://instagram.com/reel/xyz"))

    assert seen["max_bytes"] == 5 * 1024 * 1024


def test_dl_camino_feliz_limpia_el_directorio_temporal(monkeypatch):
    cog = _cog()
    ctx = FakeContext()
    created_dirs: list[str] = []

    def fake(url, max_bytes):
        tmp_dir = tempfile.mkdtemp(prefix="purgito_dl_test_")
        created_dirs.append(tmp_dir)
        path = os.path.join(tmp_dir, "video.mp4")
        with open(path, "wb") as f:
            f.write(b"fake-mp4-bytes")
        return path, False

    monkeypatch.setattr(download_mod, "_download_video", fake)

    asyncio.run(cog.dl.callback(cog, ctx, url="https://instagram.com/reel/xyz"))

    assert len(ctx.reply_files) == 1
    assert not os.path.exists(created_dirs[0])


def test_dl_no_sube_video_sensible_fuera_de_un_canal_nsfw(monkeypatch):
    cog = _cog()
    ctx = FakeContext(channel_is_nsfw=False)
    created_dirs: list[str] = []

    def fake(url, max_bytes):
        tmp_dir = tempfile.mkdtemp(prefix="purgito_dl_test_")
        created_dirs.append(tmp_dir)
        path = os.path.join(tmp_dir, "video.mp4")
        with open(path, "wb") as f:
            f.write(b"fake-mp4-bytes")
        return path, True

    monkeypatch.setattr(download_mod, "_download_video", fake)

    asyncio.run(cog.dl.callback(cog, ctx, url="https://x.com/user/status/123"))

    assert ctx.reply_files == []
    assert len(ctx.replies) == 1
    assert not os.path.exists(created_dirs[0])


def test_dl_sube_video_sensible_en_un_canal_nsfw(monkeypatch):
    cog = _cog()
    ctx = FakeContext(channel_is_nsfw=True)
    monkeypatch.setattr(
        download_mod, "_download_video", _fake_download_factory(is_sensitive=True)
    )

    asyncio.run(cog.dl.callback(cog, ctx, url="https://x.com/user/status/123"))

    assert len(ctx.reply_files) == 1
    assert ctx.replies == [i18n.t("general.sent_by", "es", user="<@42>")]


# ── comando dl: "Enviado por <usuario>" ───────────────────────────────────────
#
# Si borran el mensaje del comando, el video del bot queda sin rastro de quién
# lo pidió: el crédito va en el propio mensaje del bot, pero solo donde ese
# mensaje sale suelto -- un comando por prefijo dentro de un servidor (ver
# download.reply_with_file).


def test_dl_por_prefijo_en_un_servidor_firma_quien_lo_pidio(monkeypatch):
    cog = _cog()
    ctx = FakeContext()
    monkeypatch.setattr(download_mod, "_download_video", _fake_download_factory())

    asyncio.run(cog.dl.callback(cog, ctx, url="https://instagram.com/reel/xyz"))

    assert len(ctx.reply_files) == 1
    assert ctx.replies == [i18n.t("general.sent_by", "es", user="<@42>")]


def test_dl_firma_sin_ping_extra_pero_conserva_el_ping_del_reply(monkeypatch):
    # Quien pidió el video ya recibe el ping del reply: la mención del texto no
    # debe sumar otro, ni abrir la puerta a pings de everyone/roles.
    cog = _cog()
    ctx = FakeContext()
    monkeypatch.setattr(download_mod, "_download_video", _fake_download_factory())

    asyncio.run(cog.dl.callback(cog, ctx, url="https://instagram.com/reel/xyz"))

    mentions = ctx.reply_kwargs[0]["allowed_mentions"]
    assert mentions.to_dict() == {"replied_user": True, "parse": []}


def test_dl_como_slash_no_firma_porque_discord_ya_muestra_quien_lo_uso(monkeypatch):
    cog = _cog()
    ctx = FakeContext(interaction=SimpleNamespace())
    monkeypatch.setattr(download_mod, "_download_video", _fake_download_factory())

    asyncio.run(cog.dl.callback(cog, ctx, url="https://instagram.com/reel/xyz"))

    assert len(ctx.reply_files) == 1
    assert ctx.replies == []
    assert "allowed_mentions" not in ctx.reply_kwargs[0]


def test_dl_en_un_dm_no_firma_porque_solo_estan_el_usuario_y_el_bot(monkeypatch):
    cog = _cog()
    ctx = FakeContext(guild_id=None)
    monkeypatch.setattr(download_mod, "_download_video", _fake_download_factory())

    asyncio.run(cog.dl.callback(cog, ctx, url="https://instagram.com/reel/xyz"))

    assert len(ctx.reply_files) == 1
    assert ctx.replies == []
    assert "allowed_mentions" not in ctx.reply_kwargs[0]


def test_dl_no_firma_los_mensajes_de_error(monkeypatch):
    # El crédito es solo para el video subido: un aviso de error no es
    # contenido que haya que atribuir.
    cog = _cog()
    ctx = FakeContext()

    def fake(url, max_bytes):
        raise DownloadFailed("privado o borrado")

    monkeypatch.setattr(download_mod, "_download_video", fake)

    asyncio.run(cog.dl.callback(cog, ctx, url="https://instagram.com/reel/xyz"))

    assert ctx.replies == [i18n.t("download.dl.failed", "es")]


def test_dl_video_demasiado_grande(monkeypatch):
    cog = _cog()
    ctx = FakeContext()

    def fake(url, max_bytes):
        raise DownloadTooLarge(max_bytes)

    monkeypatch.setattr(download_mod, "_download_video", fake)

    asyncio.run(cog.dl.callback(cog, ctx, url="https://instagram.com/reel/xyz"))

    assert len(ctx.replies) == 1
    assert ctx.reply_files == []


def test_dl_descarga_fallida(monkeypatch):
    cog = _cog()
    ctx = FakeContext()

    def fake(url, max_bytes):
        raise DownloadFailed("privado o borrado")

    monkeypatch.setattr(download_mod, "_download_video", fake)

    asyncio.run(cog.dl.callback(cog, ctx, url="https://instagram.com/reel/xyz"))

    assert len(ctx.replies) == 1
    assert ctx.reply_files == []


def test_dl_post_sin_video_responde_mensaje_propio(monkeypatch):
    cog = _cog()
    ctx = FakeContext()

    def fake(url, max_bytes):
        raise NoVideoInPost("There is no video in this post")

    monkeypatch.setattr(download_mod, "_download_video", fake)

    asyncio.run(cog.dl.callback(cog, ctx, url="https://instagram.com/reel/xyz"))

    assert len(ctx.replies) == 1
    assert ctx.reply_files == []


def test_dl_error_generico_no_revienta_y_responde_algo(monkeypatch):
    cog = _cog()
    ctx = FakeContext()

    asyncio.run(cog.dl_error(ctx, ValueError("boom")))

    assert len(ctx.replies) == 1


# ── _download_video: fallback a syndication en Twitter/X ──────────────────────
#
# X exige login vía la API graphql (la que yt-dlp usa por default sin
# cookies) para cualquier tuit marcado "sensible", aunque sea público -- ver
# el docstring de _download_video. Estos tests mockean yt_dlp.YoutubeDL
# directamente (en vez de _download_video como los de arriba) para cubrir
# ese reintento.


class _FakeYDL:
    """Registra los ydl_opts de cada instanciación en `calls` y simula
    extract_info/prepare_filename escribiendo un archivo real (para que los
    chequeos de os.path.getsize de _download_video funcionen)."""

    def __init__(
        self,
        calls,
        should_fail,
        opts,
        age_limit=0,
        fail_message="NSFW tweet requires authentication",
    ):
        self.calls = calls
        self.should_fail = should_fail
        self.opts = opts
        self.age_limit = age_limit
        self.fail_message = fail_message
        calls.append(opts)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def extract_info(self, url, download=True):
        if self.should_fail(self.opts):
            raise yt_dlp.utils.DownloadError(self.fail_message)
        return {"id": "vid", "age_limit": self.age_limit}

    def prepare_filename(self, info):
        tmp_dir = os.path.dirname(self.opts["outtmpl"])
        path = os.path.join(tmp_dir, "vid.mp4")
        with open(path, "wb") as f:
            f.write(b"contenido")
        return path


def _patch_ydl(
    monkeypatch,
    should_fail,
    age_limit=0,
    fail_message="NSFW tweet requires authentication",
):
    calls: list[dict] = []
    monkeypatch.setattr(
        download_mod.yt_dlp,
        "YoutubeDL",
        lambda opts: _FakeYDL(calls, should_fail, opts, age_limit, fail_message),
    )
    return calls


def test_download_video_reintenta_con_syndication_si_twitter_pide_login(monkeypatch):
    calls = _patch_ydl(
        monkeypatch, should_fail=lambda opts: "extractor_args" not in opts
    )

    path, is_sensitive = download_mod._download_video(
        "https://x.com/user/status/123", 1024 * 1024
    )

    assert os.path.exists(path)
    assert is_sensitive is False
    assert len(calls) == 2
    assert "extractor_args" not in calls[0]
    assert calls[1]["extractor_args"] == {"twitter": {"api": ["syndication"]}}


def test_download_video_propaga_age_limit_como_is_sensitive(monkeypatch):
    # El tuit sensible que forzó el reintento con syndication sigue viniendo
    # marcado como tal en el info que devuelve esa API -- lo único que cambia
    # es que ya no hace falta login para leerlo.
    _patch_ydl(
        monkeypatch, should_fail=lambda opts: "extractor_args" not in opts, age_limit=18
    )

    _path, is_sensitive = download_mod._download_video(
        "https://x.com/user/status/123", 1024 * 1024
    )

    assert is_sensitive is True


def test_download_video_no_reintenta_en_sitios_que_no_son_twitter(monkeypatch):
    calls = _patch_ydl(monkeypatch, should_fail=lambda opts: True)

    with pytest.raises(DownloadFailed):
        download_mod._download_video("https://instagram.com/reel/xyz", 1024 * 1024)

    assert len(calls) == 1


def test_download_video_detecta_post_sin_video_en_instagram(monkeypatch):
    # Mensaje real que tira instagram.py cuando el post es una foto, sin
    # ningún video adentro -- no debería confundirse con un DownloadFailed
    # genérico (post privado/borrado/etc).
    calls = _patch_ydl(
        monkeypatch,
        should_fail=lambda opts: True,
        fail_message="There is no video in this post",
    )

    with pytest.raises(NoVideoInPost):
        download_mod._download_video("https://instagram.com/reel/xyz", 1024 * 1024)

    assert len(calls) == 1


def test_download_video_detecta_post_sin_video_en_twitter_sin_reintentar(monkeypatch):
    # Mismo caso que arriba pero en Twitter/X: message real de twitter.py.
    # No tiene sentido reintentar con syndication -- el post no tiene video,
    # no es un problema de login.
    calls = _patch_ydl(
        monkeypatch,
        should_fail=lambda opts: True,
        fail_message="No video could be found in this tweet",
    )

    with pytest.raises(NoVideoInPost):
        download_mod._download_video("https://x.com/user/status/123", 1024 * 1024)

    assert len(calls) == 1


def test_download_video_falla_si_syndication_tambien_falla(monkeypatch):
    calls = _patch_ydl(monkeypatch, should_fail=lambda opts: True)

    with pytest.raises(DownloadFailed):
        download_mod._download_video("https://twitter.com/user/status/123", 1024 * 1024)

    assert len(calls) == 2


def test_download_video_no_deja_directorios_temporales_al_fallar(monkeypatch):
    created_dirs: list[str] = []
    real_mkdtemp = tempfile.mkdtemp

    def tracked_mkdtemp(*args, **kwargs):
        d = real_mkdtemp(*args, **kwargs)
        created_dirs.append(d)
        return d

    monkeypatch.setattr(download_mod.tempfile, "mkdtemp", tracked_mkdtemp)
    _patch_ydl(monkeypatch, should_fail=lambda opts: True)

    with pytest.raises(DownloadFailed):
        download_mod._download_video("https://twitter.com/user/status/123", 1024 * 1024)

    assert len(created_dirs) == 2
    assert not any(os.path.exists(d) for d in created_dirs)


# ── _download_video: respaldo con cobalt ──────────────────────────────────────
#
# Solo corre si yt-dlp falló de forma genérica (DownloadFailed) Y hay una
# instancia configurada. Se mockea cobalt.download_video por completo (los
# detalles del cliente están en test_cobalt.py) y yt_dlp.YoutubeDL como en los
# tests de syndication de arriba.


def _cobalt_encendido(monkeypatch, fake_download):
    """Prende el respaldo y reemplaza la descarga; devuelve la lista de
    llamadas (url, max_bytes)."""
    monkeypatch.setattr(cobalt, "COBALT_API_URL", "http://127.0.0.1:9000")
    calls: list[tuple[str, int]] = []

    def fake(url, max_bytes):
        calls.append((url, max_bytes))
        return fake_download(url, max_bytes)

    monkeypatch.setattr(cobalt, "download_video", fake)
    return calls


def _cobalt_ok(url, max_bytes):
    tmp_dir = tempfile.mkdtemp(prefix="purgito_dl_test_")
    path = os.path.join(tmp_dir, "cobalt_video.mp4")
    with open(path, "wb") as f:
        f.write(b"de-cobalt")
    return path


def test_download_video_usa_cobalt_si_yt_dlp_falla(monkeypatch):
    _patch_ydl(monkeypatch, should_fail=lambda opts: True)
    calls = _cobalt_encendido(monkeypatch, _cobalt_ok)

    path, is_sensitive = download_mod._download_video(
        "https://instagram.com/reel/xyz", 5 * 1024 * 1024
    )

    shutil.rmtree(os.path.dirname(path), ignore_errors=True)
    assert calls == [("https://instagram.com/reel/xyz", 5 * 1024 * 1024)]
    assert os.path.basename(path) == "cobalt_video.mp4"
    # Cobalt no informa si el contenido es sensible: nunca queda marcado.
    assert is_sensitive is False


def test_download_video_no_toca_cobalt_si_yt_dlp_anda(monkeypatch):
    _patch_ydl(monkeypatch, should_fail=lambda opts: False)
    calls = _cobalt_encendido(monkeypatch, _cobalt_ok)

    path, _ = download_mod._download_video(
        "https://instagram.com/reel/xyz", 1024 * 1024
    )

    shutil.rmtree(os.path.dirname(path), ignore_errors=True)
    assert calls == []


def test_download_video_sin_cobalt_configurado_falla_como_siempre(monkeypatch):
    _patch_ydl(monkeypatch, should_fail=lambda opts: True)
    calls = _cobalt_encendido(monkeypatch, _cobalt_ok)
    monkeypatch.setattr(cobalt, "COBALT_API_URL", "")

    with pytest.raises(DownloadFailed):
        download_mod._download_video("https://instagram.com/reel/xyz", 1024 * 1024)

    assert calls == []


def test_download_video_no_prueba_cobalt_con_un_post_sin_video(monkeypatch):
    _patch_ydl(
        monkeypatch,
        should_fail=lambda opts: True,
        fail_message="There is no video in this post",
    )
    calls = _cobalt_encendido(monkeypatch, _cobalt_ok)

    with pytest.raises(NoVideoInPost):
        download_mod._download_video("https://instagram.com/reel/xyz", 1024 * 1024)

    assert calls == []


def test_download_video_prueba_cobalt_si_yt_dlp_dice_sin_video_en_un_tuit(
    monkeypatch,
):
    # El extractor de X de yt-dlp reporta "No video could be found" también con
    # tuits que sí tienen video.
    _patch_ydl(
        monkeypatch,
        should_fail=lambda opts: True,
        fail_message="No video could be found in this tweet",
    )
    calls = _cobalt_encendido(monkeypatch, _cobalt_ok)

    path, _ = download_mod._download_video("https://x.com/u/status/1", 1024 * 1024)

    shutil.rmtree(os.path.dirname(path), ignore_errors=True)
    assert calls == [("https://x.com/u/status/1", 1024 * 1024)]


def test_download_video_tuit_de_fotos_sigue_siendo_sin_video(monkeypatch):
    _patch_ydl(
        monkeypatch,
        should_fail=lambda opts: True,
        fail_message="No video could be found in this tweet",
    )

    def solo_fotos(url, max_bytes):
        raise cobalt.CobaltNoVideo("cobalt devolvió una imagen")

    _cobalt_encendido(monkeypatch, solo_fotos)

    with pytest.raises(NoVideoInPost):
        download_mod._download_video("https://x.com/u/status/1", 1024 * 1024)


def test_download_video_no_prueba_cobalt_si_yt_dlp_dice_que_pesa_de_mas(monkeypatch):
    _patch_ydl(
        monkeypatch,
        should_fail=lambda opts: True,
        fail_message="File is larger than max-filesize",
    )
    calls = _cobalt_encendido(monkeypatch, _cobalt_ok)

    with pytest.raises(DownloadTooLarge):
        download_mod._download_video("https://instagram.com/reel/xyz", 1024 * 1024)

    assert calls == []


def test_download_video_en_twitter_prueba_cobalt_despues_de_syndication(monkeypatch):
    ydl_calls = _patch_ydl(monkeypatch, should_fail=lambda opts: True)
    cobalt_calls = _cobalt_encendido(monkeypatch, _cobalt_ok)

    path, _ = download_mod._download_video("https://x.com/user/status/123", 1024 * 1024)

    shutil.rmtree(os.path.dirname(path), ignore_errors=True)
    assert len(ydl_calls) == 2
    assert len(cobalt_calls) == 1


@pytest.mark.parametrize(
    "cobalt_error, expected",
    [
        (cobalt.CobaltTooLarge(1024), DownloadTooLarge),
        (cobalt.CobaltNoVideo("picker sin videos"), NoVideoInPost),
        (cobalt.CobaltError("instancia caída"), DownloadFailed),
    ],
)
def test_download_video_traduce_los_errores_de_cobalt(
    monkeypatch, cobalt_error, expected
):
    _patch_ydl(monkeypatch, should_fail=lambda opts: True)

    def fail(url, max_bytes):
        raise cobalt_error

    _cobalt_encendido(monkeypatch, fail)

    with pytest.raises(expected):
        download_mod._download_video("https://instagram.com/reel/xyz", 1024 * 1024)


def test_dl_sube_el_video_que_bajo_cobalt(monkeypatch):
    # De punta a punta por el comando: yt-dlp falla, cobalt entrega el archivo.
    _patch_ydl(monkeypatch, should_fail=lambda opts: True)
    _cobalt_encendido(monkeypatch, _cobalt_ok)
    cog = _cog()
    ctx = FakeContext()

    asyncio.run(cog.dl.callback(cog, ctx, url="https://instagram.com/reel/xyz"))

    assert len(ctx.reply_files) == 1


# ── _embed_video_url / _embed_image_url / _is_direct_media_host /
# _fetch_direct_media_bytes ───────────────────────────────────────────────
#
# Usados por "purgito gif" (cogs/imagefx.py) para bajar el video o imagen
# EMBEBIDOS de un mensaje respondido (Embed.video / Embed.image) cuando no
# hay adjunto -- ej. NotSoBot reposteando su propio resultado como embed en
# vez de como adjunto de Discord. A diferencia de Embed.url (la página de
# origen que ya usa _reply_target_url), esto es el archivo reproducible en
# sí.


def test_embed_video_url_extrae_el_video_del_embed():
    message = SimpleNamespace(
        embeds=[
            SimpleNamespace(
                video=SimpleNamespace(
                    url="https://cdn.discordapp.com/attachments/1/2/clip.mp4"
                )
            )
        ]
    )

    assert (
        download_mod._embed_video_url(message)
        == "https://cdn.discordapp.com/attachments/1/2/clip.mp4"
    )


def test_embed_video_url_ignora_embeds_sin_video():
    message = SimpleNamespace(embeds=[SimpleNamespace(video=None, url="https://x.com")])

    assert download_mod._embed_video_url(message) is None


def test_embed_video_url_sin_embeds_devuelve_none():
    assert download_mod._embed_video_url(SimpleNamespace(embeds=[])) is None


def test_embed_video_url_tolera_embeds_sin_atributo_video():
    # Un discord.Embed real siempre tiene .video (un EmbedProxy vacío si no
    # hay video) -- pero cualquier otro objeto con forma de embed no debería
    # romper esto con un AttributeError.
    message = SimpleNamespace(embeds=[SimpleNamespace(url="https://x.com")])

    assert download_mod._embed_video_url(message) is None


def test_embed_image_url_extrae_la_imagen_del_embed():
    message = SimpleNamespace(
        embeds=[
            SimpleNamespace(
                image=SimpleNamespace(
                    url="https://cdn.discordapp.com/attachments/1/2/foto.webp"
                )
            )
        ]
    )

    assert (
        download_mod._embed_image_url(message)
        == "https://cdn.discordapp.com/attachments/1/2/foto.webp"
    )


def test_embed_image_url_ignora_embeds_sin_imagen():
    message = SimpleNamespace(embeds=[SimpleNamespace(image=None, url="https://x.com")])

    assert download_mod._embed_image_url(message) is None


def test_embed_image_url_sin_embeds_devuelve_none():
    assert download_mod._embed_image_url(SimpleNamespace(embeds=[])) is None


def test_embed_image_url_tolera_embeds_sin_atributo_image():
    message = SimpleNamespace(embeds=[SimpleNamespace(url="https://x.com")])

    assert download_mod._embed_image_url(message) is None


def test_embed_image_url_no_se_confunde_con_un_video_en_el_mismo_embed():
    # Un embed puede tener video e imagen (ej. la miniatura) a la vez --
    # cada helper busca su propio campo, no el primero que encuentre.
    message = SimpleNamespace(
        embeds=[
            SimpleNamespace(
                video=SimpleNamespace(url="https://cdn.discordapp.com/x.mp4"),
                image=SimpleNamespace(url="https://cdn.discordapp.com/x-thumb.webp"),
            )
        ]
    )

    assert download_mod._embed_video_url(message) == "https://cdn.discordapp.com/x.mp4"
    assert (
        download_mod._embed_image_url(message)
        == "https://cdn.discordapp.com/x-thumb.webp"
    )


@pytest.mark.parametrize(
    "url",
    [
        "https://cdn.discordapp.com/attachments/1/2/clip.mp4",
        "https://media.discordapp.net/attachments/1/2/clip.mp4",
        "https://sub.cdn.discordapp.com/attachments/1/2/clip.mp4",
    ],
)
def test_is_direct_media_host_acepta_el_cdn_de_discord(url):
    assert download_mod._is_direct_media_host(url)


@pytest.mark.parametrize(
    "url",
    [
        "https://evil.com/clip.mp4",
        "https://discordapp.com.evil.com/clip.mp4",
        "not-a-url",
        "",
    ],
)
def test_is_direct_media_host_rechaza_hosts_de_terceros(url):
    assert not download_mod._is_direct_media_host(url)


def test_fetch_direct_media_bytes_descarga_desde_un_host_de_confianza(monkeypatch):
    class _Resp:
        status_code = 200
        headers = {}

        def iter_content(self, chunk_size=None):
            yield b"video-bytes"

        def close(self):
            pass

    monkeypatch.setattr(r2, "fetch_public_url", lambda *a, **k: _Resp())

    data = asyncio.run(
        download_mod._fetch_direct_media_bytes(
            "https://cdn.discordapp.com/attachments/1/2/clip.mp4", 1024
        )
    )

    assert data == b"video-bytes"


def test_fetch_direct_media_bytes_rechaza_host_no_confiable():
    data = asyncio.run(
        download_mod._fetch_direct_media_bytes("https://evil.com/clip.mp4", 1024)
    )

    assert data is None


def test_fetch_direct_media_bytes_respeta_el_limite_de_tamano_por_content_length(
    monkeypatch,
):
    class _Resp:
        status_code = 200
        headers = {"Content-Length": "2048"}

        def iter_content(self, chunk_size=None):
            yield b"x" * 2048

        def close(self):
            pass

    monkeypatch.setattr(r2, "fetch_public_url", lambda *a, **k: _Resp())

    data = asyncio.run(
        download_mod._fetch_direct_media_bytes(
            "https://cdn.discordapp.com/attachments/1/2/clip.mp4", 1024
        )
    )

    assert data is None


def test_fetch_direct_media_bytes_respeta_el_limite_de_tamano_sin_content_length(
    monkeypatch,
):
    # Sin Content-Length hay que cortar mientras se van sumando los chunks.
    class _Resp:
        status_code = 200
        headers = {}

        def iter_content(self, chunk_size=None):
            yield b"x" * 2048

        def close(self):
            pass

    monkeypatch.setattr(r2, "fetch_public_url", lambda *a, **k: _Resp())

    data = asyncio.run(
        download_mod._fetch_direct_media_bytes(
            "https://cdn.discordapp.com/attachments/1/2/clip.mp4", 1024
        )
    )

    assert data is None


def test_fetch_direct_media_bytes_devuelve_none_si_el_status_no_es_200(monkeypatch):
    class _Resp:
        status_code = 404
        headers = {}

        def close(self):
            pass

    monkeypatch.setattr(r2, "fetch_public_url", lambda *a, **k: _Resp())

    data = asyncio.run(
        download_mod._fetch_direct_media_bytes(
            "https://cdn.discordapp.com/attachments/1/2/clip.mp4", 1024
        )
    )

    assert data is None


def test_fetch_direct_media_bytes_rechaza_ssrf():
    # Mismo filtro que fetch_gif_bytes en cogs/gifs.py: r2.fetch_public_url
    # bloquea IPs no públicamente enrutables, aunque el host esté en la
    # allowlist -- acá lo confirmamos con hosts que no pasan _is_direct_media_host
    # (127.0.0.1/metadata no son cdn.discordapp.com/media.discordapp.net).
    assert (
        asyncio.run(
            download_mod._fetch_direct_media_bytes(
                "http://127.0.0.1/internal.mp4", 1024
            )
        )
        is None
    )
