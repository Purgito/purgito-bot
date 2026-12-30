"""Límites Premium de `dl`/`gif`, entrega por enlace temporal e idioma en MDs."""

import asyncio
import os
import tempfile
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import discord
import pytest
from discord import app_commands

import cogs.download as download_mod
import cogs.imagefx as imagefx
import cogs.premium as premium
import i18n
import r2

MB = 1024 * 1024
LINK = "https://www.tiktok.com/@a/video/1"


@pytest.fixture
def is_premium(monkeypatch):
    monkeypatch.setattr(premium, "is_premium_guild", lambda gid: gid == 7)


# ── Límites ─────────────────────────────────────────────────────────────────


def test_dl_gratis_sigue_atado_al_limite_de_discord(monkeypatch, is_premium):
    monkeypatch.setattr(r2, "temp_available", lambda: True)
    assert download_mod._download_limit(1, 10 * MB) == 10 * MB
    assert download_mod._download_limit(None, 10 * MB) == 10 * MB
    assert download_mod._download_limit(1, 500 * MB) == 100 * MB


def test_dl_premium_amplia_solo_si_hay_bucket_temporal(monkeypatch, is_premium):
    monkeypatch.setattr(r2, "temp_available", lambda: True)
    assert download_mod._download_limit(7, 10 * MB) == 250 * MB
    monkeypatch.setattr(r2, "temp_available", lambda: False)
    assert download_mod._download_limit(7, 10 * MB) == 10 * MB


def test_limites_de_gif(is_premium):
    free = imagefx._gif_limits(SimpleNamespace(id=1, filesize_limit=50 * MB))
    assert free == (25 * MB, 10 * MB, 10 * MB)
    paid = imagefx._gif_limits(SimpleNamespace(id=7, filesize_limit=50 * MB))
    assert paid == (100 * MB, 25 * MB, 50 * MB)


def test_limite_de_subida_en_md_y_en_servidor():
    default = discord.utils.DEFAULT_FILE_SIZE_LIMIT_BYTES
    dm_text = SimpleNamespace(guild=None, interaction=None)
    assert download_mod._discord_upload_limit(dm_text) == default
    dm_slash = SimpleNamespace(
        guild=None, interaction=SimpleNamespace(filesize_limit=50 * MB)
    )
    assert download_mod._discord_upload_limit(dm_slash) == 50 * MB
    boosted = SimpleNamespace(
        guild=SimpleNamespace(filesize_limit=100 * MB), interaction=None
    )
    assert download_mod._discord_upload_limit(boosted) == 100 * MB


# ── Entrega ─────────────────────────────────────────────────────────────────


class _Typing:
    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


def _run_dl(monkeypatch, *, size, guild_id=7, upload_url="https://tmp.test/dl/a.mp4"):
    replies = []

    async def reply(content=None, *, file=None, **kwargs):
        replies.append((content, file))

    ctx = SimpleNamespace(
        guild=SimpleNamespace(id=guild_id, filesize_limit=1 * MB),
        author=SimpleNamespace(id=42, mention="<@42>"),
        interaction=None,
        channel=SimpleNamespace(is_nsfw=lambda: False),
        message=SimpleNamespace(reference=None),
        typing=_Typing,
        reply=reply,
    )

    def fake_download(url, max_bytes):
        path = os.path.join(tempfile.mkdtemp(), "v.mp4")
        with open(path, "wb") as f:
            f.write(b"0" * size)
        return path, False

    async def locale(_ctx):
        return "es"

    monkeypatch.setattr(download_mod, "_download_video", fake_download)
    monkeypatch.setattr(download_mod, "context_locale", locale)
    monkeypatch.setattr(r2, "temp_available", lambda: True)
    monkeypatch.setattr(r2, "upload_temp_file_sync", lambda path: upload_url)
    cog = download_mod.Download(bot=None)
    asyncio.run(download_mod.Download.dl.callback(cog, ctx, url=LINK))
    return replies


def test_lo_que_no_cabe_en_discord_sale_como_enlace(monkeypatch, is_premium):
    [(content, file)] = _run_dl(monkeypatch, size=2 * MB)
    assert file is None
    assert "https://tmp.test/dl/a.mp4" in content
    assert "<@42>" in content


def test_lo_que_cabe_se_adjunta(monkeypatch, is_premium):
    [(_content, file)] = _run_dl(monkeypatch, size=1000)
    assert file is not None


def test_si_falla_la_subida_se_avisa(monkeypatch, is_premium):
    [(content, file)] = _run_dl(monkeypatch, size=2 * MB, upload_url=None)
    assert file is None
    assert content == i18n.t("download.dl.link_failed", "es")


# ── Bucket temporal ─────────────────────────────────────────────────────────


class _FakeS3:
    def __init__(self):
        now = datetime.now(timezone.utc)
        self.objects = {
            "dl/viejo.mp4": now - timedelta(hours=25),
            "dl/nuevo.mp4": now - timedelta(hours=1),
        }
        self.uploads = []

    def upload_file(self, path, bucket, key, ExtraArgs):
        self.uploads.append((bucket, key, ExtraArgs))

    def delete_object(self, Bucket, Key):
        del self.objects[Key]

    def get_paginator(self, _name):
        page = {
            "Contents": [
                {"Key": k, "Size": 1, "LastModified": v}
                for k, v in self.objects.items()
            ]
        }
        return SimpleNamespace(paginate=lambda **kwargs: [dict(page)])


@pytest.fixture
def fake_r2(monkeypatch):
    client = _FakeS3()
    monkeypatch.setenv("R2_TEMP_BUCKET", "tmp")
    monkeypatch.setenv("R2_TEMP_PUBLIC_URL", "https://tmp.test/")
    monkeypatch.setattr(r2, "get_client", lambda: client)
    return client


def test_el_temporal_usa_una_key_aleatoria(fake_r2):
    first = r2.upload_temp_file_sync("/x/video privado de alguien.mp4")
    second = r2.upload_temp_file_sync("/x/video privado de alguien.mp4")
    assert first != second
    assert first.startswith("https://tmp.test/dl/") and first.endswith(".mp4")
    assert "privado" not in first
    assert fake_r2.uploads[0][0] == "tmp"


def test_borra_solo_los_temporales_vencidos(fake_r2):
    assert r2.delete_expired_temp_files_sync() == 1
    assert list(fake_r2.objects) == ["dl/nuevo.mp4"]


def test_sin_bucket_temporal_no_cae_en_el_bucket_viejo(monkeypatch):
    monkeypatch.setenv("R2_BUCKET_NAME", "viejo")
    monkeypatch.setenv("R2_PUBLIC_URL", "https://viejo.test")
    assert r2.bucket_for(r2.TEMP) == ""
    assert r2.public_base(r2.TEMP) == ""
    assert not r2.temp_available()


# ── Idioma ──────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "discord_locale, expected",
    [
        (discord.Locale.spain_spanish, "es"),
        (discord.Locale.latin_american_spanish, "es"),
        (discord.Locale.american_english, "en"),
        (discord.Locale.japanese, "en"),
        (discord.Locale.brazil_portuguese, "en"),
    ],
)
def test_client_locale(discord_locale, expected):
    assert i18n.client_locale(discord_locale) == expected


def _ctx(*, guild, locale=None, guild_integration=True):
    interaction = None
    if locale is not None:
        interaction = SimpleNamespace(
            locale=locale, is_guild_integration=lambda: guild_integration
        )
    return SimpleNamespace(guild=guild, interaction=interaction)


def test_context_locale(monkeypatch):
    async def configured(guild_id):
        return "es"

    monkeypatch.setattr(i18n, "guild_locale", configured)
    guild = SimpleNamespace(id=1)
    english = discord.Locale.american_english

    def run(ctx):
        return asyncio.run(i18n.context_locale(ctx))

    assert run(_ctx(guild=None, locale=english)) == "en"
    assert run(_ctx(guild=guild, locale=english)) == "es"
    assert run(_ctx(guild=guild, locale=english, guild_integration=False)) == "en"
    assert run(_ctx(guild=None)) == "es"


@pytest.mark.parametrize(
    "locale, expected",
    [
        (discord.Locale.japanese, "Video link"),
        (discord.Locale.american_english, "Video link"),
        (discord.Locale.spain_spanish, None),
    ],
)
def test_traduccion_del_parametro_de_dl(locale, expected):
    command = download_mod.Download.dl.app_command
    context = app_commands.TranslationContext(
        location=app_commands.TranslationContextLocation.parameter_description,
        data=command.parameters[0],
    )
    result = asyncio.run(
        i18n.CommandTranslator().translate(
            app_commands.locale_str("x"), locale, context
        )
    )
    assert result is None if expected is None else result.startswith(expected)
