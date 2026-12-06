"""Lógica de negocio de Sunfast, sin nada de HTTP ni OAuth.

Todo lo que ve un cliente pasa por aquí. Reglas clave:
- Un cliente solo ve los viajes de SU empresa (filtro en el servidor, nunca en el prompt).
- Nunca se expone el bloque `interno` (proveedor, costo) ni documentos marcados `interno: true`.
- La cotización usa el margen como parámetro.
"""

from __future__ import annotations

import json
import math
import os
import threading
import unicodedata
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

DATA_PATH = Path(os.environ.get("SUNFAST_DATA", Path(__file__).parent / "data" / "sunfast-demo.json"))

NOT_FOUND = "No encuentro esa carga en tu cuenta."


def load_data(path: Path | str = DATA_PATH) -> dict[str, Any]:
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def norm(text: str | None) -> str:
    """Minúsculas, sin acentos, sin espacios sobrantes. 'Tránsito ' -> 'transito'."""
    if not text:
        return ""
    t = unicodedata.normalize("NFKD", text)
    t = "".join(c for c in t if not unicodedata.combining(c))
    return " ".join(t.lower().split())


def city_key(text: str | None) -> str:
    """'Guadalajara, Jal.' y 'guadalajara' comparan igual."""
    return norm((text or "").split(",")[0])


# ---------------------------------------------------------------- usuarios

def find_user(data: dict, email: str, codigo: str) -> dict | None:
    email_n = (email or "").strip().lower()
    for u in data["usuarios"]:
        if u["email"].lower() == email_n and u["codigo"] == (codigo or "").strip():
            return u
    return None


def user_by_email(data: dict, email: str | None) -> dict | None:
    for u in data["usuarios"]:
        if email and u["email"].lower() == email.lower():
            return u
    return None


# ---------------------------------------------------------------- candado

def visible_trips(data: dict, user: dict) -> list[dict]:
    """Viajes que el usuario autenticado puede ver. El filtro por empresa vive aquí."""
    if user.get("rol") == "equipo":
        return list(data["viajes"])
    empresa = user.get("empresa")
    if not empresa:
        return []
    return [v for v in data["viajes"] if v.get("empresa") == empresa]


PUBLIC_FIELDS = (
    "folio", "empresa", "estado", "origen", "destino", "equipo", "producto",
    "fecha_carga", "fecha_entrega", "unidad", "operador", "gps_url", "factura",
)
# precio_cliente se omite a propósito: evita que el asistente lo confunda con el pago al transportista.


def public_trip(v: dict) -> dict:
    """Copia segura de un viaje: lista blanca de campos, sin `interno`, sin documentos internos."""
    out = {k: v.get(k) for k in PUBLIC_FIELDS if v.get(k) is not None}
    out["documentos"] = [
        {"nombre": d["nombre"], "url": d["url"]}
        for d in v.get("documentos", [])
        if d.get("interno") is False
    ]
    return out


def my_trips(data: dict, user: dict, estado: str | None = None) -> list[dict]:
    trips = visible_trips(data, user)
    if estado:
        trips = [v for v in trips if norm(v.get("estado")) == norm(estado)]
    return [public_trip(v) for v in trips]


def track(data: dict, user: dict, folio: str) -> dict | None:
    folio = str(folio).strip().lstrip("#")
    for v in visible_trips(data, user):
        if v["folio"] == folio:
            return public_trip(v)
    return None  # igual si no existe o si es de otra empresa: no revelamos nada


# ---------------------------------------------------------------- cotización

EQUIPOS = {"seco": "Seco", "caja seca": "Seco", "refrigerado": "Refrigerado", "refri": "Refrigerado",
           "thermo": "Refrigerado", "termo": "Refrigerado", "reefer": "Refrigerado"}


def normalize_equipo(equipo: str) -> str:
    return EQUIPOS.get(norm(equipo), equipo.strip().capitalize())


def quote(data: dict, origen: str, destino: str, equipo: str,
          margen: float | None = None, hoy: date | None = None) -> dict:
    """precio = promedio(3 costos más bajos) / (1 - margen), redondeado hacia arriba.

    - Solo cuenta el costo MÁS RECIENTE de cada proveedor para esa ruta y equipo.
    - Ese costo debe estar vigente: fecha + vigencia_dias >= hoy.
    - Con menos de 3 costos no hay precio automático.
    Nunca devuelve proveedores ni costos individuales.
    """
    if margen is None:
        margen = float(os.environ.get("MARGEN", data.get("margen", 0.12)))
    if hoy is None:
        hoy = date.fromisoformat(os.environ.get("HOY", data.get("hoy") or date.today().isoformat()))
    if not 0 <= margen < 1:
        raise ValueError("margen debe estar entre 0 y 1")

    eq = normalize_equipo(equipo)
    o, d = city_key(origen), city_key(destino)

    latest: dict[str, dict] = {}
    for c in data["costos_proveedor"]:
        if city_key(c["origen"]) != o or city_key(c["destino"]) != d or c["equipo"] != eq:
            continue
        prev = latest.get(c["proveedor"])
        if prev is None or c["fecha"] > prev["fecha"]:
            latest[c["proveedor"]] = c

    vigentes = [
        c["costo"] for c in latest.values()
        if date.fromisoformat(c["fecha"]) + timedelta(days=c["vigencia_dias"]) >= hoy
    ]

    ruta = {"origen": origen, "destino": destino, "equipo": eq}
    if len(vigentes) < 3:
        return {**ruta, "precio": None, "moneda": "MXN",
                "mensaje": "No hay suficientes tarifas vigentes para un precio automático. "
                           "Un ejecutivo de Sunfast te enviará la cotización."}

    tres = sorted(vigentes)[:3]
    promedio = Decimal(sum(tres)) / Decimal(3)
    precio = promedio / (Decimal(1) - Decimal(str(margen)))
    return {**ruta, "precio": int(math.ceil(precio)), "moneda": "MXN", "iva": "sin IVA", "por": "viaje"}


# ---------------------------------------------------------------- pedir camión

_counter_lock = threading.Lock()
_counter = 0


def next_reference() -> str:
    global _counter
    with _counter_lock:
        _counter += 1
        return f"SF-{_counter:04d}"


def reset_references() -> None:
    global _counter
    with _counter_lock:
        _counter = 0


MESES = ["ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic"]


def fecha_corta(iso: str) -> str:
    d = date.fromisoformat(iso)
    return f"{d.day} {MESES[d.month - 1]}"


def build_order(user: dict, origen: str, destino: str, fecha: str, equipo: str,
                producto: str | None = None) -> dict:
    date.fromisoformat(fecha)  # valida AAAA-MM-DD
    eq = normalize_equipo(equipo)
    empresa = user.get("empresa") or user.get("nombre")
    ruta = f"{origen} → {destino}"
    ref = next_reference()
    return {
        "referencia": ref,
        "empresa": empresa,
        "ruta": ruta,
        "origen": origen,
        "destino": destino,
        "fecha": fecha,
        "equipo": eq,
        "producto": producto,
        "solicitante": user.get("nombre"),
        # Texto listo para Slack ("text") o Discord ("content"):
        "text": f"{ref} · {empresa} · {ruta} · {fecha_corta(fecha)} · {eq}" + (f" · {producto}" if producto else ""),
    }
