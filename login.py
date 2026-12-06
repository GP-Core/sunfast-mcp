"""Pantalla de inicio de sesión de Sunfast (paso /login del flujo OAuth).

Aquí vive solo la interfaz: plantillas en templates/, estilos en static/.
La validación de credenciales sigue en logic.find_user() y la emisión del código
OAuth en SunfastOAuth.complete_login() (server.py).
"""

from __future__ import annotations

import html
from pathlib import Path
from string import Template

BASE = Path(__file__).parent
_LOGIN = Template((BASE / "templates" / "login.html").read_text(encoding="utf-8"))
_AVISO = Template((BASE / "templates" / "aviso.html").read_text(encoding="utf-8"))

# Lista blanca de archivos públicos. Se sirve SOLO lo que está aquí (nada de rutas libres → sin path traversal).
_STATIC_FILES = {
    "login.css": "text/css; charset=utf-8",
    "logo.png": "image/png",
    "favicon.png": "image/png",
    "fonts/bricolage-grotesque-400.woff2": "font/woff2",
    "fonts/bricolage-grotesque-600.woff2": "font/woff2",
}
STATIC = {name: ((BASE / "static" / name).read_bytes(), mime) for name, mime in _STATIC_FILES.items()}

CLIENTE_GENERICO = "tu asistente"

# Sin form-action: tras el POST redirigimos al redirect_uri del cliente OAuth (claude.ai,
# chatgpt.com…) y form-action bloquearía esa redirección.
HEADERS = {
    "Cache-Control": "no-store",
    "X-Frame-Options": "DENY",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Content-Security-Policy": ("default-src 'none'; style-src 'self'; img-src 'self'; font-src 'self'; "
                               "base-uri 'none'; frame-ancestors 'none'"),
}

_ICONO_ERROR = (
    '<svg viewBox="0 0 20 20" aria-hidden="true" focusable="false">'
    '<circle cx="10" cy="10" r="9" fill="none" stroke="currentColor" stroke-width="1.6"/>'
    '<path d="M10 5.5v5.5" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"/>'
    '<circle cx="10" cy="14.2" r="1.1" fill="currentColor"/></svg>'
)


def render_login(req: str, email: str = "", error: str | None = None, cliente: str | None = None) -> str:
    """HTML del formulario. Todo valor externo se escapa aquí."""
    cliente = (cliente or "").strip()[:60] or CLIENTE_GENERICO
    bloque_error = ""
    invalido = ""
    if error:
        bloque_error = f'<p class="error" id="error" role="alert">{_ICONO_ERROR}<span>{html.escape(error)}</span></p>'
        invalido = ' aria-invalid="true" aria-describedby="error"'
    return _LOGIN.substitute(
        req=html.escape(req),
        email=html.escape(email),
        cliente=html.escape(cliente),
        error=bloque_error,
        invalido=invalido,
    )


def render_aviso(titulo: str, mensaje: str) -> str:
    return _AVISO.substitute(titulo=html.escape(titulo), mensaje=html.escape(mensaje))


def nombre_cliente(oauth, req: str) -> str | None:
    """Nombre con el que se registró el cliente OAuth (p. ej. "Claude"), si lo mandó."""
    client_id = oauth.pending[req][0]
    info = oauth.clients.get(client_id)
    return getattr(info, "client_name", None) if info else None


def register(mcp, oauth, data: dict) -> None:
    """Registra GET/POST /login y la hoja de estilos en el servidor MCP."""
    from starlette.requests import Request
    from starlette.responses import HTMLResponse, RedirectResponse, Response

    import logic

    def pagina(body: str, status: int = 200) -> HTMLResponse:
        return HTMLResponse(body, status, headers=HEADERS)

    def vencida() -> HTMLResponse:
        return pagina(render_aviso("La solicitud venció",
                                   "Vuelve a conectar Sunfast desde tu asistente para iniciar sesión de nuevo."), 400)

    @mcp.custom_route("/login", methods=["GET", "POST"])
    async def login(request: Request) -> Response:
        if request.method == "GET":
            req = request.query_params.get("req", "")
            if req not in oauth.pending:
                return vencida()
            return pagina(render_login(req, cliente=nombre_cliente(oauth, req)))

        form = await request.form()
        req, email, codigo = str(form.get("req", "")), str(form.get("email", "")), str(form.get("codigo", ""))
        if req not in oauth.pending:
            return vencida()
        user = logic.find_user(data, email, codigo)
        if not user:
            return pagina(render_login(req, email=email, error="Revisa tu correo y tu código de cliente.",
                                       cliente=nombre_cliente(oauth, req)), 401)
        return RedirectResponse(oauth.complete_login(req, user["email"]), status_code=302)

    def archivo(nombre: str) -> Response:
        item = STATIC.get(nombre)
        if item is None:
            return Response("No encontrado", 404)
        cuerpo, mime = item
        largo = "max-age=300" if nombre.endswith(".css") else "max-age=86400"
        return Response(cuerpo, media_type=mime,
                        headers={"Cache-Control": f"public, {largo}", "X-Content-Type-Options": "nosniff"})

    @mcp.custom_route("/static/{nombre:path}", methods=["GET"])
    async def static_file(request: Request) -> Response:
        return archivo(request.path_params["nombre"])

    @mcp.custom_route("/favicon.ico", methods=["GET"])
    async def favicon(request: Request) -> Response:
        return archivo("favicon.png")
