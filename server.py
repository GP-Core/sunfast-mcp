"""Servidor MCP remoto de Sunfast.

- MCP por Streamable HTTP en  {PUBLIC_URL}/mcp
- OAuth 2.1 + PKCE + registro dinámico de clientes (lo que esperan Claude y ChatGPT)
- Login con correo + código (usuarios de data/sunfast-demo.json)
- Los tokens van firmados con SECRET_KEY (HMAC), así sobreviven a un reinicio del servidor.

Correr:  uvicorn server:app --host 0.0.0.0 --port 8000 --proxy-headers
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import os
import secrets
import time
from typing import Any

import asyncio
import urllib.request
from dotenv import load_dotenv
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.auth.provider import (
    AccessToken,
    AuthorizationCode,
    AuthorizationParams,
    AuthorizeError,
    RefreshToken,
    TokenError,
    construct_redirect_uri,
)
from mcp.server.auth.settings import AuthSettings, ClientRegistrationOptions, RevocationOptions
from mcp.server.mcpserver import MCPServer
from mcp.shared.auth import OAuthClientInformationFull, OAuthToken

import logic
import login

load_dotenv()
log = logging.getLogger("sunfast")
logging.basicConfig(level=logging.INFO)

# En Render basta con no poner PUBLIC_URL: usa RENDER_EXTERNAL_URL, que Render define solo.
PUBLIC_URL = (os.environ.get("PUBLIC_URL") or os.environ.get("RENDER_EXTERNAL_URL")
              or "http://localhost:8000").rstrip("/")
SECRET_KEY = os.environ.get("SECRET_KEY") or secrets.token_hex(32)  # sin SECRET_KEY, los tokens mueren al reiniciar
WEBHOOK_URL = os.environ.get("WEBHOOK_URL", "")
ACCESS_TTL = int(os.environ.get("ACCESS_TOKEN_TTL", 7 * 24 * 3600))
REFRESH_TTL = 30 * 24 * 3600
SCOPE = "sunfast"

DATA = logic.load_data()

log.info("PUBLIC_URL = %s  (el conector va en %s/mcp)", PUBLIC_URL, PUBLIC_URL)
if not PUBLIC_URL.startswith("https://"):
    log.warning("PUBLIC_URL no es https: solo sirve para pruebas locales; un celular no podrá conectarse.")
if not os.environ.get("SECRET_KEY"):
    log.warning("Sin SECRET_KEY: los tokens y clientes OAuth dejarán de valer al reiniciar.")


# ------------------------------------------------------------------ tokens firmados

def _b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def _unb64(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def sign(payload: dict) -> str:
    body = _b64(json.dumps(payload, separators=(",", ":")).encode())
    sig = _b64(hmac.new(SECRET_KEY.encode(), body.encode(), hashlib.sha256).digest())
    return f"{body}.{sig}"


def unsign(token: str) -> dict | None:
    try:
        body, sig = token.split(".")
        good = _b64(hmac.new(SECRET_KEY.encode(), body.encode(), hashlib.sha256).digest())
        if not hmac.compare_digest(sig, good):
            return None
        data = json.loads(_unb64(body))
        if data.get("exp") and data["exp"] < time.time():
            return None
        return data
    except Exception:
        return None


# ------------------------------------------------------------------ proveedor OAuth

def _client_secret(client_id: str) -> str:
    """Secreto del cliente derivado de SECRET_KEY: no hace falta guardarlo en ningún lado."""
    return hmac.new(SECRET_KEY.encode(), b"cs:" + client_id.encode(), hashlib.sha256).hexdigest()


class SunfastOAuth:
    """Servidor de autorización mínimo. Tokens y clientes firmados (sobreviven a reinicios);
    solo los códigos de un solo uso y los logins en curso viven en memoria."""

    def __init__(self) -> None:
        self.clients: dict[str, OAuthClientInformationFull] = {}  # caché; la verdad está en el client_id firmado
        self.pending: dict[str, tuple[str, AuthorizationParams]] = {}  # login_id -> (client_id, params)
        self.codes: dict[str, AuthorizationCode] = {}

    # Registro dinámico (RFC 7591).
    # El client_id ES el registro firmado: si el servidor se reinicia (o Render se duerme),
    # el conector que ya estaba dado de alta en Claude/ChatGPT sigue siendo válido.
    async def get_client(self, client_id: str) -> OAuthClientInformationFull | None:
        cached = self.clients.get(client_id)
        if cached:
            return cached
        p = unsign(client_id)
        if not p or p.get("t") != "c":
            return None
        try:
            client = OAuthClientInformationFull(
                client_id=client_id,
                client_secret=_client_secret(client_id) if p["am"] != "none" else None,
                client_secret_expires_at=0 if p["am"] != "none" else None,
                redirect_uris=p["ru"],
                token_endpoint_auth_method=p["am"],
                grant_types=p["gt"],
                response_types=p["rt"],
                scope=p.get("sc"),
                client_name=p.get("cn"),
            )
        except Exception:
            return None
        self.clients[client_id] = client
        return client

    async def register_client(self, client_info: OAuthClientInformationFull) -> None:
        # El SDK devuelve este mismo objeto en la respuesta de /register, así que lo
        # reescribimos aquí: client_id firmado + secreto derivado de SECRET_KEY.
        client_info.client_id = sign({
            "t": "c",
            "ru": [str(u) for u in client_info.redirect_uris or []],
            "am": client_info.token_endpoint_auth_method,
            "gt": list(client_info.grant_types),
            "rt": list(client_info.response_types),
            "sc": client_info.scope,
            "cn": (client_info.client_name or "")[:60] or None,
        })
        if client_info.client_secret is not None:
            client_info.client_secret = _client_secret(client_info.client_id)
        self.clients[client_info.client_id] = client_info

    # /authorize -> mandamos al usuario a nuestra pantalla de login
    async def authorize(self, client: OAuthClientInformationFull, params: AuthorizationParams) -> str:
        login_id = secrets.token_urlsafe(24)
        self.pending[login_id] = (client.client_id, params)
        return f"{PUBLIC_URL}/login?req={login_id}"

    def complete_login(self, login_id: str, email: str) -> str:
        client_id, params = self.pending.pop(login_id)
        code = secrets.token_urlsafe(32)
        self.codes[code] = AuthorizationCode(
            code=code,
            scopes=params.scopes or [SCOPE],
            expires_at=time.time() + 300,
            client_id=client_id,
            code_challenge=params.code_challenge,
            redirect_uri=params.redirect_uri,
            redirect_uri_provided_explicitly=params.redirect_uri_provided_explicitly,
            resource=params.resource,
            subject=email,
        )
        return construct_redirect_uri(str(params.redirect_uri), code=code, state=params.state)

    async def load_authorization_code(self, client, authorization_code: str) -> AuthorizationCode | None:
        code = self.codes.get(authorization_code)
        if code and code.client_id == client.client_id and code.expires_at > time.time():
            return code
        return None

    def _issue(self, client_id: str, email: str, scopes: list[str], resource: str | None) -> OAuthToken:
        now = int(time.time())
        access = sign({"t": "a", "sub": email, "cid": client_id, "sc": scopes, "res": resource, "exp": now + ACCESS_TTL})
        refresh = sign({"t": "r", "sub": email, "cid": client_id, "sc": scopes, "res": resource, "exp": now + REFRESH_TTL})
        return OAuthToken(access_token=access, token_type="Bearer", expires_in=ACCESS_TTL,
                          refresh_token=refresh, scope=" ".join(scopes))

    async def exchange_authorization_code(self, client, authorization_code: AuthorizationCode) -> OAuthToken:
        if self.codes.pop(authorization_code.code, None) is None:
            raise TokenError("invalid_grant", "código ya usado")
        return self._issue(client.client_id, authorization_code.subject, authorization_code.scopes,
                           authorization_code.resource)

    async def load_refresh_token(self, client, refresh_token: str) -> RefreshToken | None:
        p = unsign(refresh_token)
        if not p or p.get("t") != "r" or p.get("cid") != client.client_id:
            return None
        return RefreshToken(token=refresh_token, client_id=p["cid"], scopes=p["sc"], expires_at=p["exp"],
                            resource=p.get("res"), subject=p["sub"])

    async def exchange_refresh_token(self, client, refresh_token: RefreshToken, scopes: list[str]) -> OAuthToken:
        return self._issue(client.client_id, refresh_token.subject, scopes or refresh_token.scopes,
                           refresh_token.resource)

    async def load_access_token(self, token: str) -> AccessToken | None:
        p = unsign(token)
        if not p or p.get("t") != "a":
            return None
        return AccessToken(token=token, client_id=p["cid"], scopes=p["sc"], expires_at=p["exp"],
                           resource=p.get("res"), subject=p["sub"])

    async def revoke_token(self, token) -> None:  # tokens firmados: expiran solos
        return None

    async def exchange_identity_assertion(self, client, params) -> OAuthToken:
        raise TokenError("unsupported_grant_type")


oauth = SunfastOAuth()

mcp = MCPServer(
    name="Sunfast",
    instructions=(
        "Conector de Sunfast Logística para clientes. Usa las herramientas para consultar cargas, "
        "rastrear un folio, cotizar un viaje y pedir un camión. Responde en español. "
        "Si una herramienta dice que no encuentra la carga o que un dato no está disponible, dilo tal cual; "
        "nunca inventes costos, proveedores ni pagos al transportista."
    ),
    auth_server_provider=oauth,
    auth=AuthSettings(
        issuer_url=PUBLIC_URL,
        resource_server_url=f"{PUBLIC_URL}/mcp",
        validate_token_resource=False,
        client_registration_options=ClientRegistrationOptions(
            enabled=True, valid_scopes=[SCOPE], default_scopes=[SCOPE]
        ),
        revocation_options=RevocationOptions(enabled=False),
    ),
)


# ------------------------------------------------------------------ quién es el usuario

class NoAutorizado(Exception):
    pass


def current_user() -> dict:
    """El usuario sale SIEMPRE del token OAuth, nunca de un parámetro que mande el modelo."""
    tok = get_access_token()
    user = logic.user_by_email(DATA, tok.subject if tok else None)
    if not user:
        raise NoAutorizado("Sesión no válida. Vuelve a conectar el conector de Sunfast.")
    return user


# ------------------------------------------------------------------ herramientas MCP

@mcp.tool(title="Mis cargas")
def mis_cargas(estado: str | None = None) -> dict:
    """Lista las cargas (viajes) de la empresa del usuario.

    estado: filtro opcional, por ejemplo "En tránsito", "Por confirmar", "Entregado", "Facturado".
    Para "¿qué cargas tengo en tránsito?" usa estado="En tránsito".
    """
    user = current_user()
    cargas = logic.my_trips(DATA, user, estado)
    return {"empresa": user.get("empresa"), "total": len(cargas), "cargas": cargas}


@mcp.tool(title="Rastrear carga")
def rastrear(folio: str | int) -> dict:
    """Estado, unidad, operador, fechas, GPS y documentos de una carga por su folio (ej. 20418).

    Solo encuentra cargas de la empresa del usuario. No incluye costos de proveedor ni pagos al
    transportista: ese dato no está disponible para clientes.
    """
    user = current_user()
    carga = logic.track(DATA, user, folio)
    if carga is None:
        return {"encontrada": False, "mensaje": logic.NOT_FOUND}
    return {"encontrada": True, "carga": carga,
            "nota": "El costo del transportista y el proveedor son datos internos: no están disponibles."}


@mcp.tool(title="Cotizar viaje")
def cotizar(origen: str, destino: str, equipo: str) -> dict:
    """Cotiza un viaje completo. Precio por viaje en MXN, sin IVA.

    origen/destino: ciudad (ej. "Guadalajara", "Ensenada").
    equipo: "Seco" (caja seca) o "Refrigerado".
    """
    current_user()
    return logic.quote(DATA, origen, destino, equipo)


def post_webhook(payload: dict) -> int:
    req = urllib.request.Request(WEBHOOK_URL, data=json.dumps(payload, ensure_ascii=False).encode(),
                                 headers={"Content-Type": "application/json", "User-Agent": "sunfast-mcp"})
    with urllib.request.urlopen(req, timeout=10) as r:
        return r.status


@mcp.tool(title="Pedir camión")
async def pedir_camion(origen: str, destino: str, fecha: str, equipo: str, producto: str | None = None) -> dict:
    """Registra una solicitud de camión y avisa al equipo de Sunfast. Devuelve una referencia SF-XXXX.

    origen/destino: ciudad. fecha: fecha de carga en formato AAAA-MM-DD (el año actual es 2026).
    equipo: "Seco" o "Refrigerado". producto: qué se carga (opcional).
    """
    user = current_user()
    try:
        orden = logic.build_order(user, origen, destino, fecha, equipo, producto)
    except ValueError:
        return {"ok": False, "mensaje": "La fecha debe ir en formato AAAA-MM-DD."}

    aviso = "sin webhook configurado"
    if WEBHOOK_URL:
        try:
            status = await asyncio.to_thread(post_webhook, {**orden, "content": orden["text"]})
            aviso = "enviado" if status < 400 else f"error {status}"
        except Exception as e:  # el pedido queda registrado aunque falle el aviso
            log.warning("webhook falló: %s", e)
            aviso = "falló"
    log.info("pedido %s aviso=%s", orden["referencia"], aviso)
    return {"ok": True, "referencia": orden["referencia"], "mensaje": "Solicitud registrada.",
            "resumen": orden["text"], "aviso_equipo": aviso}


# ------------------------------------------------------------------ pantalla de login (login.py)

login.register(mcp, oauth, DATA)


@mcp.custom_route("/", methods=["GET"])
async def home(request: Request) -> Response:
    return JSONResponse({"servicio": "Sunfast MCP", "mcp": f"{PUBLIC_URL}/mcp", "ok": True})


# host="0.0.0.0" desactiva la protección DNS-rebinding de localhost para aceptar el dominio público.
app = mcp.streamable_http_app(streamable_http_path="/mcp", stateless_http=True, host="0.0.0.0")

if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="0.0.0.0", port=int(os.environ.get("PORT", 8000)), proxy_headers=True,
                forwarded_allow_ips="*")
