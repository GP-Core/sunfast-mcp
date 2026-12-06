import login


def test_formulario_sin_error():
    page = login.render_login("abc123")
    assert 'name="req" value="abc123"' in page
    assert 'role="alert"' not in page
    assert "aria-invalid" not in page
    assert "tu asistente" in page


def test_nombre_del_cliente_oauth():
    page = login.render_login("abc", cliente="Claude")
    assert "Conecta <strong>Claude</strong>" in page
    assert "no se comparte con Claude" in page


def test_error_accesible_y_conserva_correo():
    page = login.render_login("abc", email="ana@uno.example", error="Revisa tu correo y tu código de cliente.")
    assert 'role="alert"' in page
    assert page.count('aria-invalid="true"') == 2
    assert 'value="ana@uno.example"' in page


def test_escapa_valores_externos():
    xss = '"><script>alert(1)</script>'
    page = login.render_login(xss, email=xss, cliente=xss)
    assert "<script>" not in page
    assert "&lt;script&gt;" in page


def test_aviso_escapado():
    page = login.render_aviso("<b>t</b>", "m & m")
    assert "<b>t</b>" not in page
    assert "m &amp; m" in page


def test_csp_no_bloquea_la_redireccion_oauth():
    # form-action bloquearía el 302 hacia el redirect_uri de Claude/ChatGPT.
    assert "form-action" not in login.HEADERS["Content-Security-Policy"]
    assert "frame-ancestors 'none'" in login.HEADERS["Content-Security-Policy"]


def test_csp_permite_logo_y_fuentes_propios():
    csp = login.HEADERS["Content-Security-Policy"]
    assert "img-src 'self'" in csp and "font-src 'self'" in csp
    assert "script-src" not in csp and "'unsafe-inline'" not in csp


def test_archivos_estaticos_de_marca_existen():
    for nombre in ("login.css", "logo.png", "favicon.png", "fonts/bricolage-grotesque-400.woff2",
                   "fonts/bricolage-grotesque-600.woff2"):
        cuerpo, mime = login.STATIC[nombre]
        assert len(cuerpo) > 0 and mime


def test_solo_se_sirve_lo_de_la_lista_blanca():
    assert "../server.py" not in login.STATIC and "login.py" not in login.STATIC
    assert ".env" not in login.STATIC


def test_plantillas_referencian_solo_archivos_servidos():
    import re
    for pagina in (login.render_login("r"), login.render_aviso("t", "m")):
        for ruta in re.findall(r'(?:src|href)="/static/([^"]+)"', pagina):
            assert ruta in login.STATIC, ruta
    css_urls = re.findall(r'url\("/static/([^"]+)"\)', login.STATIC["login.css"][0].decode())
    assert css_urls and all(u in login.STATIC for u in css_urls)
