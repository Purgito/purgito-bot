"""D1 (auditoría 2026-12-01): el Centro de Privacidad es accesible a cualquier cuenta de Discord.

Autenticar (quién eres) no es autorizar la administración de servidores: una cuenta sin
Gestionar servidor inicia sesión y ve solo sus propios datos; los paneles y endpoints de
administración, Premium y facturación siguen cerrados para ella. Datos sintéticos.
"""

import asyncio

import aiohttp
import pytest

import db
import generation
import webapi

MANAGE_GUILD = 0x20
VIEW_ONLY = 0x400


class _R:
    def __init__(self, status, body):
        self.status, self._b = status, body

    async def json(self):
        return self._b

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False


class _Http:
    def __init__(self, uid, guilds):
        self.uid, self.guilds = uid, guilds

    def post(self, url, **kw):
        return _R(200, {"access_token": "tok-sintetico"})

    def get(self, url, **kw):
        if url.endswith("/users/@me"):
            return _R(200, {"id": str(self.uid), "username": "u", "global_name": "U"})
        if url.endswith("/users/@me/guilds"):
            return _R(200, self.guilds)
        raise AssertionError(url)


class _Req:
    headers: dict = {}
    remote = "203.0.113.50"
    query = {"code": "c", "state": "s"}

    def __init__(self, uid, guilds):
        self.app = {"http": _Http(uid, guilds)}


def _login(monkeypatch, guilds, uid=424242, return_to=None):
    webapi._rate_auth_callback.clear()
    session = {"oauth_state": "s"}
    if return_to:
        session["auth_return_to"] = return_to

    async def gs(_r):
        return session

    monkeypatch.setattr(webapi, "get_session", gs)

    async def go():
        with pytest.raises(webapi.web.HTTPFound) as e:
            await webapi._auth_callback(_Req(uid, guilds))
        return str(e.value.location)

    return asyncio.run(go()), session


def _g(perms, owner=False):
    return [{"id": "1", "name": "srv", "owner": owner, "permissions": str(perms)}]


# ── Login ────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "guilds",
    [_g(VIEW_ONLY), [], _g(0)],
    ids=["sin_permisos", "sin_servidores", "perm_0"],
)
def test_cuenta_sin_servidores_administrables_inicia_sesion_y_va_a_privacidad(
    monkeypatch, guilds
):
    loc, session = _login(monkeypatch, guilds)
    assert session["user_id"] == 424242 or str(session["user_id"]) == "424242"
    assert session["can_manage"] is False
    assert loc == "/es/perfil/privacidad"


def test_cuenta_sin_permisos_conserva_idioma_en_el_destino(monkeypatch):
    loc, _ = _login(monkeypatch, _g(VIEW_ONLY), return_to="/en/perfil/servidores")
    assert loc == "/en/perfil/privacidad"


def test_cuenta_sin_permisos_respeta_destino_privacidad(monkeypatch):
    loc, _ = _login(monkeypatch, _g(VIEW_ONLY), return_to="/es/perfil/privacidad")
    assert loc == "/es/perfil/privacidad"


@pytest.mark.parametrize("guilds", [_g(MANAGE_GUILD), _g(0, owner=True), _g(0x8)])
def test_administrador_sigue_yendo_a_servidores(monkeypatch, guilds):
    loc, session = _login(monkeypatch, guilds)
    assert session["can_manage"] is True
    assert loc == "/es/perfil/servidores"


def test_sesion_anterior_al_campo_se_trata_como_administradora():
    assert webapi._can_administer({"user_id": 1}) is True
    assert webapi._can_administer({"user_id": 1, "can_manage": False}) is False


# ── Autorización: barrido de TODAS las rutas con una sesión sin permisos ─────

_PUBLIC_OR_OWN = (
    "/health",
    "/metrics",
    "/internal/",
    "/webhooks/",
    "/api/status",
    "/auth/",
    "/api/embeds/share/",
    "/api/me/privacy",
    "/api/me",  # exacto, ver abajo
    "/studio",
)


def _routes():
    original = webapi.DASHBOARD_ENABLED
    webapi.DASHBOARD_ENABLED = True
    webapi._runner = None

    class Bot:
        guilds: list = []

        def get_guild(self, _):
            return None

    async def run():
        await webapi.start_web_server(Bot())
        out = sorted(
            {
                (r.method, r.resource.canonical)
                for r in webapi._runner.app.router.routes()
                if r.resource is not None and r.method not in ("HEAD", "*")
            }
        )
        return out

    try:
        loop = asyncio.new_event_loop()
        out = loop.run_until_complete(run())
        return out, loop
    finally:
        webapi.DASHBOARD_ENABLED = original


def _is_open_to_any_account(path):
    return (
        path == "/api/me"
        or path.startswith("/api/me/privacy")
        or path.startswith(("/health", "/metrics", "/internal/", "/webhooks/"))
        or path.startswith(("/api/status", "/auth/", "/api/embeds/share/"))
        or path.startswith("/studio")
    )


def test_cuenta_sin_permisos_no_llega_a_ninguna_ruta_de_administracion(monkeypatch):
    """Cualquier ruta que no sea del propio Centro de Privacidad (ni pública) debe negar
    a una sesión autenticada sin permisos. No se enumeran: se leen del router real."""
    session = {"user_id": 777, "can_manage": False, "sid": "s1", "access_token": "t"}

    async def gs(_r):
        return session

    monkeypatch.setattr(webapi, "get_session", gs)

    async def never_revoked(_sid):
        return False

    monkeypatch.setattr(webapi, "is_session_revoked", never_revoked)

    async def parece_admin(_request, force=False):
        # Peor caso: aunque Discord listara el servidor como administrable, la sesión
        # marcada sin permisos (can_manage=False) debe seguir negada por sí sola.
        return [{"id": "123", "name": "srv"}]

    monkeypatch.setattr(webapi, "_fetch_manage_guilds", parece_admin)
    routes, loop = _routes()
    try:

        async def run():
            statuses = {}
            base = f"http://127.0.0.1:{webapi.WEB_PORT}"
            async with aiohttp.ClientSession() as http:
                for method, path in routes:
                    if _is_open_to_any_account(path):
                        continue
                    url = base + path.replace("{guild_id}", "123").replace(
                        "{", "1"
                    ).replace("}", "")
                    async with http.request(
                        method, url, json={}, allow_redirects=False
                    ) as r:
                        statuses[(method, path)] = r.status
            return statuses

        statuses = loop.run_until_complete(run())
        loop.run_until_complete(webapi.stop_web_server())
    finally:
        loop.close()
    assert len(statuses) > 80  # se recorrió el router real, no una lista corta
    # /api/me/guilds responde 200 a propósito, pero con listas vacías (se comprueba aparte).
    assert statuses.pop(("GET", "/api/me/guilds")) == 200
    abiertas = {k: v for k, v in statuses.items() if v not in (401, 403)}
    assert not abiertas, f"rutas que NO niegan a una cuenta sin permisos: {abiertas}"


def test_me_guilds_de_cuenta_sin_permisos_esta_vacio(monkeypatch):
    session = {"user_id": 777, "can_manage": False, "sid": "s"}

    async def gs(_r):
        return session

    async def nr(_s):
        return False

    monkeypatch.setattr(webapi, "get_session", gs)
    monkeypatch.setattr(webapi, "is_session_revoked", nr)

    class Req:
        query: dict = {}
        app: dict = {}

    resp = asyncio.run(webapi._api_me_guilds(Req()))
    assert resp.status == 200 and resp.text == '{"configured": [], "available": []}'


def test_cuenta_sin_permisos_y_con_datos_solo_ve_los_suyos(monkeypatch):
    """Exportación, exclusión y eliminación operan sobre la sesión; nada acepta un user_id."""
    from types import SimpleNamespace
    from unittest.mock import MagicMock

    from cogs.chat import Chat
    from datetime import datetime, timezone

    asyncio.run(db.init_db())

    def m(mid, uid, text):
        return SimpleNamespace(
            id=mid,
            channel=SimpleNamespace(id=5),
            author=SimpleNamespace(id=uid, display_name=f"u{uid}", bot=False),
            content=text,
            created_at=datetime.now(timezone.utc),
        )

    async def go():
        conn = await db.get_db()
        async with db._db_lock:
            for t in ("user_corpus", "corpus_messages", "excluded_users"):
                await conn.execute(f"DELETE FROM {t}")
            await conn.commit()
        cog = Chat(MagicMock())
        await cog._save_message_to_corpus(
            900, m(1, 777, "texto sintetico de la persona uno")
        )
        await cog._save_message_to_corpus(
            900, m(2, 888, "texto sintetico de otra persona dos")
        )
        export_777 = await db.build_user_export(777)
        export_888 = await db.build_user_export(888)
        return export_777, export_888

    e777, e888 = asyncio.run(go())
    dump777 = str(e777)
    assert "persona uno" in dump777 and "otra persona dos" not in dump777
    assert "otra persona dos" in str(e888) and "persona uno" not in str(e888)

    # Un usuario sin datos obtiene un estado vacío, no un error.
    e_none = asyncio.run(db.build_user_export(999))
    assert "persona" not in str(e_none)

    # El handler usa solo la sesión: pasar otro user_id por la query no cambia el sujeto.
    session = {"user_id": 777, "can_manage": False, "sid": "s"}

    async def gs(_r):
        return session

    monkeypatch.setattr(webapi, "get_session", gs)

    async def nr(_s):
        return False

    monkeypatch.setattr(webapi, "is_session_revoked", nr)

    class Req:
        query = {"user_id": "888"}
        headers: dict = {}
        remote = "203.0.113.1"
        match_info: dict = {}
        app = {"bot": SimpleNamespace(get_guild=lambda _g: None)}

    resp = asyncio.run(webapi._api_me_privacy_export_get(Req()))
    body = resp.text if hasattr(resp, "text") else str(resp.body)
    assert "persona uno" in body and "otra persona dos" not in body
    assert resp.status == 200
    generation.reset_guild_caches(900)
