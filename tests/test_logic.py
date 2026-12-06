from datetime import date

import pytest

import logic

DATA = logic.load_data()
ANA = logic.user_by_email(DATA, "ana@uno.example")
BETO = logic.user_by_email(DATA, "beto@dos.example")


# ---------- cotización

def test_cotizacion_gdl_ensenada_seco_es_75000():
    q = logic.quote(DATA, "Guadalajara", "Ensenada", "seco", margen=0.12, hoy=date(2026, 12, 5))
    assert q["precio"] == 75000


def test_cotizacion_acepta_nombres_completos_y_acentos():
    q = logic.quote(DATA, "Guadalajara, Jal.", "ENSENADA, B.C.", "Caja seca", margen=0.12, hoy=date(2026, 12, 5))
    assert q["precio"] == 75000


def test_cotizacion_margen_es_parametro():
    # (64000+66000+68000)/3 = 66000 ; 66000/0.8 = 82500
    q = logic.quote(DATA, "Guadalajara", "Ensenada", "Seco", margen=0.20, hoy=date(2026, 12, 5))
    assert q["precio"] == 82500


def test_cotizacion_usa_costo_mas_reciente_y_descarta_vencidos():
    # Épsilon (55000) está vencido; de Alfa cuenta 64000 (reciente), no 60000.
    q = logic.quote(DATA, "Guadalajara", "Ensenada", "Seco", margen=0.0, hoy=date(2026, 12, 5))
    assert q["precio"] == 66000


def test_cotizacion_menos_de_tres_costos_sin_precio():
    q = logic.quote(DATA, "Culiacán", "Ensenada", "Seco", margen=0.12, hoy=date(2026, 12, 5))
    assert q["precio"] is None


def test_cotizacion_equipo_debe_coincidir():
    # Hermosillo->Tijuana: 3 refrigerados vigentes, solo 1 seco.
    assert logic.quote(DATA, "Hermosillo", "Tijuana", "Refrigerado", 0.12, date(2026, 12, 5))["precio"] == 50000
    assert logic.quote(DATA, "Hermosillo", "Tijuana", "Seco", 0.12, date(2026, 12, 5))["precio"] is None


def test_cotizacion_vigencia_vence():
    # Al 2026-12-17 ya venció Carga Gamma (12-01 + 15 días) -> quedan Alfa, Beta, Delta.
    q = logic.quote(DATA, "Guadalajara", "Ensenada", "Seco", 0.12, date(2026, 12, 17))
    assert q["precio"] == 83334  # ceil((64000+66000+90000)/3/0.88)


def test_cotizacion_no_expone_proveedores():
    q = logic.quote(DATA, "Guadalajara", "Ensenada", "Seco", 0.12, date(2026, 12, 5))
    texto = str(q)
    for p in ("Alfa", "Beta", "Gamma", "Delta", "64000"):
        assert p not in texto


# ---------- candado por empresa

def test_ana_en_transito_solo_ve_20418():
    cargas = logic.my_trips(DATA, ANA, "en transito")
    assert [c["folio"] for c in cargas] == ["20418"]


def test_ana_no_ve_cargas_de_otra_empresa():
    folios = {c["folio"] for c in logic.my_trips(DATA, ANA)}
    assert folios == {"20418", "20402", "20425", "20390"}
    assert logic.track(DATA, ANA, "20431") is None
    assert logic.track(DATA, BETO, "20418") is None


def test_folio_inexistente_igual_que_ajeno():
    assert logic.track(DATA, ANA, "99999") is None


@pytest.mark.parametrize("user", [ANA, BETO])
def test_nunca_sale_informacion_interna(user):
    for c in logic.my_trips(DATA, user):
        texto = str(c)
        assert "interno" not in texto
        assert "proveedor" not in texto.lower()
        assert "costo" not in texto
        for p in ("Transportes Alfa", "Fletes Beta", "Carga Gamma", "Línea Delta"):
            assert p not in texto
        assert all("proveedor" not in d["nombre"].lower() for d in c["documentos"])


def test_documentos_internos_se_ocultan():
    c = logic.track(DATA, ANA, "20418")
    assert [d["nombre"] for d in c["documentos"]] == ["01 Orden de servicio.pdf", "03 Carta porte.pdf"]


def test_usuario_sin_empresa_cliente_no_ve_nada():
    assert logic.visible_trips(DATA, {"rol": "cliente", "empresa": None}) == []


# ---------- login y pedidos

def test_login_correo_y_codigo():
    assert logic.find_user(DATA, "Ana@Uno.example ", "UNO-DEMO-2026")["empresa"] == "Agrícola Demo Uno"
    assert logic.find_user(DATA, "ana@uno.example", "DOS-DEMO-2026") is None


def test_pedido_referencias_consecutivas():
    logic.reset_references()
    a = logic.build_order(ANA, "Hermosillo", "Tijuana", "2026-12-07", "refrigerado", "Uva de mesa")
    b = logic.build_order(ANA, "Hermosillo", "Tijuana", "2026-12-07", "refrigerado")
    assert (a["referencia"], b["referencia"]) == ("SF-0001", "SF-0002")
    assert a["empresa"] == "Agrícola Demo Uno"
    assert a["equipo"] == "Refrigerado"
    assert a["fecha"] == "2026-12-07"
    assert "Hermosillo → Tijuana" in a["ruta"]
    assert "7 dic" in a["text"]
