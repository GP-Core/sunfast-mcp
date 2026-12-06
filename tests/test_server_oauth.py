"""El registro OAuth sobrevive a un reinicio del servidor (el client_id va firmado)."""

import asyncio
import os

import pytest

os.environ["SECRET_KEY"] = "clave-de-pruebas"
os.environ["PUBLIC_URL"] = "https://prueba.example"
pytest.importorskip("mcp")

import server  # noqa: E402
from mcp.shared.auth import OAuthClientInformationFull  # noqa: E402


def _registrar(auth_method: str = "client_secret_post") -> OAuthClientInformationFull:
    info = OAuthClientInformationFull(
        client_id="uuid-que-pone-el-sdk",
        client_secret="secreto-aleatorio" if auth_method != "none" else None,
        redirect_uris=["https://claude.ai/api/mcp/auth_callback"],
        token_endpoint_auth_method=auth_method,
        grant_types=["authorization_code", "refresh_token"],
        response_types=["code"],
        scope="sunfast",
        client_name="Claude",
    )
    asyncio.run(server.SunfastOAuth().register_client(info))
    return info


def test_cliente_sobrevive_al_reinicio():
    info = _registrar()
    nuevo = server.SunfastOAuth()  # servidor recién arrancado: caché vacía
    c = asyncio.run(nuevo.get_client(info.client_id))
    assert c is not None
    assert c.client_secret == info.client_secret
    assert [str(u) for u in c.redirect_uris] == [str(u) for u in info.redirect_uris]
    assert c.token_endpoint_auth_method == "client_secret_post"
    assert c.scope == "sunfast"


def test_cliente_publico_sin_secreto():
    info = _registrar("none")
    c = asyncio.run(server.SunfastOAuth().get_client(info.client_id))
    assert c is not None and c.client_secret is None


def test_client_id_corto_para_headers_y_urls():
    assert len(_registrar().client_id) < 450


def test_client_id_alterado_o_ajeno_se_rechaza():
    info = _registrar()
    nuevo = server.SunfastOAuth()
    cuerpo, firma = info.client_id.split(".")
    assert asyncio.run(nuevo.get_client(cuerpo + "." + "A" * len(firma))) is None
    assert asyncio.run(nuevo.get_client("51a1e48a-e658-4416-beb4-0c8dfeb9d994")) is None  # uuid viejo
    assert asyncio.run(nuevo.get_client("")) is None
    # un token de acceso no sirve como client_id
    token = server.sign({"t": "a", "sub": "ana@uno.example", "cid": "x", "sc": [], "exp": 9999999999})
    assert asyncio.run(nuevo.get_client(token)) is None


def test_secreto_depende_de_secret_key(monkeypatch):
    info = _registrar()
    monkeypatch.setattr(server, "SECRET_KEY", "otra-clave")
    assert asyncio.run(server.SunfastOAuth().get_client(info.client_id)) is None  # firma ya no cuadra
