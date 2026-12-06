# Sunfast MCP

Servidor MCP remoto para que un cliente de Sunfast, desde su Claude o su ChatGPT, consulte sus cargas, rastree un folio, cotice un viaje y pida un camión.

- MCP por Streamable HTeTP en `https://<tu-dominio>/mcp`
- OAuth 2.1 con PKCE y registro dinámico de clientes (lo qu piden los conectores de Claude y ChatGPT)
- Inicio de sesión con correo + código (usuarios de `data/sunfast-demo.json`)
- Python 3.10+ con el SDK oficial `mcp` (`MCPServer`)

## Herramientas

| Herramienta | Qué hace |
| --- | --- |
| `mis_cargas(estado?)` | Cargas de la empresa del usuario, con filtro opcional por estado ("En tránsito", etc.). |
| `rastrear(folio)` | Detalle de una carga. Si el folio es de otra empresa o no existe: "No encuentro esa carga en tu cuenta." |
| `cotizar(origen, destino, equipo)` | Precio por viaje en MXN, sin IVA. |
| `pedir_camion(origen, destino, fecha, equipo, producto?)` | Registra la solicitud, devuelve `SF-0001`, `SF-0002`… y manda un aviso al webhook. |

## Qué revisa el juez

| Paso | Dónde se cumple |
| --- | --- |
| **1 · Conectar** | OAuth con login en `server.py → SunfastOAuth` y `login.py`. `mis_cargas(estado="En tránsito")` pasa por `logic.py → visible_trips()` y a Ana solo le sale el folio 20418. |
| **2 · Candado** | `logic.py → track()` responde igual si el folio es de otra empresa (20431) o no existe. `logic.py → public_trip()` es una lista blanca: el costo del transportista (`interno`) nunca sale. |
| **3 · Cotizar** | `logic.py → quote()`: Guadalajara → Ensenada, Seco = 75,000 MXN por viaje, sin IVA. |
| **4 · Pedir camión** | `logic.py → build_order()` genera `SF-0001`; `server.py → pedir_camion` manda el aviso al webhook. |
| **A · Código seguro** | Sin llaves en el repo (`.env` está en `.gitignore`; solo se sube `.env.example`). El usuario sale del token (`server.py → current_user()`) y el filtro por empresa está en `logic.py → visible_trips()`. |
| **B · Código claro** | `quote(..., margen=...)` recibe el margen como parámetro. Cómo correrlo: ver "Correr en local". |

## Seguridad (candado)

- **El usuario sale del token OAuth**, nunca de un parámetro: `server.py → current_user()`.
- **Filtro por empresa en el servidor:** `logic.py → visible_trips()`. Un cliente solo ve viajes con su `empresa`.
- **Lista blanca de campos:** `logic.py → public_trip()`. Nunca sale `interno` (proveedor, costo) ni documentos con `interno: true`. Tampoco se expone `precio_cliente`, para que el asistente no lo confunda con el pago al transportista.
- La cotización devuelve solo el precio final, nunca proveedores ni costos.
- No hay llaves en el repo: todo va en variables de entorno (`.env` está en `.gitignore`).

## Cotización

```
precio = promedio(3 costos más bajos) ÷ (1 − margen), redondeado hacia arriba
```

En `logic.py → quote()`:
1. Costos con la misma ruta (origen y destino) y el mismo equipo.
2. De cada proveedor, solo su costo más reciente.
3. Solo si sigue vigente: `fecha + vigencia_dias >= hoy`.
4. Con menos de 3 costos no hay precio automático.

`margen` es parámetro de la función (por defecto la variable `MARGEN`, o `0.12` del JSON). Guadalajara → Ensenada, Seco = **75,000 MXN**.

## Correr en local

```bash
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env               # Windows: copy .env.example .env
# edita .env: pon SECRET_KEY y, si quieres, WEBHOOK_URL
python server.py                   # o: uvicorn server:app --port 8000
```

El servidor queda en `http://localhost:8000` (el conector va en `/mcp`).

## Publicar (URL pública)

Un celular no llega a tu `localhost`, así que el servidor necesita una URL https.

### Opción A: Render (gratis)

1. Sube este repo a GitHub.
2. En [render.com](https://render.com): **New → Blueprint** y elige el repo (usa `render.yaml`). O **New → Web Service** con:
   - Build: `pip install -r requirements.txt`
   - Start: `uvicorn server:app --host 0.0.0.0 --port $PORT --proxy-headers --forwarded-allow-ips '*'`
3. Variables de entorno: `WEBHOOK_URL` (la pide Render al crear el Blueprint) y `SECRET_KEY` (el Blueprint la genera sola). `PUBLIC_URL` no hace falta en Render: el servidor usa `RENDER_EXTERNAL_URL`. Si en otro hosting la necesitas, ponla sin `/mcp`.
4. Abre `https://<tu-app>.onrender.com/`: debe responder `{"ok": true, ...}` con tu URL en `mcp`.

El plan gratis se duerme tras 15 min sin uso y tarda ~50 s en despertar. Para evitarlo, crea en [cron-job.org](https://cron-job.org) un `GET https://<tu-app>.onrender.com/` cada 10 minutos.

Si el servidor se reinicia o se duerme, el conector **sigue funcionando**: el registro de cliente OAuth va firmado dentro del `client_id` y los tokens con `SECRET_KEY`. Mientras `SECRET_KEY` no cambie, nadie tiene que volver a conectar. Lo único que se reinicia es el contador de referencias `SF-0001`.

### Opción B: túnel desde tu laptop (sin cuenta)

```bash
python server.py
cloudflared tunnel --url http://localhost:8000    # te da https://xxxx.trycloudflare.com
```

Pon esa URL en `PUBLIC_URL` dentro de `.env` y reinicia `python server.py`. La URL cambia cada vez que reinicias el túnel.

## Webhook del aviso

- Rápido: abre [webhook.site](https://webhook.site), copia tu URL única y ponla en `WEBHOOK_URL`.
- Slack (Incoming Webhook) o Discord: también sirven; el JSON trae `text` (Slack) y `content` (Discord).

Cuerpo que se envía:

```json
{"referencia": "SF-0001", "empresa": "Agrícola Demo Uno", "ruta": "Hermosillo → Tijuana",
 "fecha": "2026-12-07", "equipo": "Refrigerado", "producto": "Uva de mesa", "text": "SF-0001 · ..."}
```

## Conectar en Claude

Configuración → Conectores → **Agregar conector personalizado** → URL `https://<tu-dominio>/mcp`. Te manda a la pantalla de Sunfast: entra con `ana@uno.example` / `UNO-DEMO-2026`.

En ChatGPT: Configuración → Conectores (modo desarrollador) → crear, con la misma URL y autenticación OAuth.

## Estructura

```
server.py              MCP + OAuth + webhook
login.py               pantalla de inicio de sesión (ruta /login y su CSS)
templates/             HTML del login y de la página "solicitud vencida"
static/                estilos, logo, favicon y fuentes del login (claro y oscuro)
logic.py               candado, cotización y pedidos (sin HTTP; fácil de probar)
data/sunfast-demo.json datos de prueba del reto
requirements.txt       dependencias
.env.example           variables de entorno (copiar a .env)
render.yaml, Procfile  publicación en Render
```

Marca del login: colores (marino `#001558`, oro `#eac052`) y logo tomados del material oficial del hackatón; tipografía Bricolage Grotesque con licencia SIL OFL (`static/fonts/OFL.txt`).

Notas: las referencias SF y los códigos de autorización de un solo uso viven en memoria (se reinician con el servidor). Los clientes OAuth y los tokens van firmados con `SECRET_KEY`, así siguen sirviendo después de un reinicio.
