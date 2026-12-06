# Sunfast MCP

Servidor MCP que hice para el Hackathon MCP Sunfast (5 de diciembre de 2026). Sirve para que un cliente de Sunfast conecte su Claude o su ChatGPT y desde ahí vea sus cargas, rastree un folio, cotice un viaje o pida un camión, sin tener que mandar un correo.

Está hecho en Python con el SDK oficial de MCP. El conector vive en `/mcp` y el inicio de sesión va por OAuth con PKCE y registro dinámico, que es lo que piden Claude y ChatGPT para un conector personalizado. Para entrar se usa el correo y el código de los usuarios de `data/sunfast-demo.json`.

## Correr en local

Necesitas Python 3.10 o más nuevo.

```bash
python -m venv .venv
.venv\Scripts\activate          # Mac/Linux: source .venv/bin/activate
pip install -r requirements.txt
copy .env.example .env          # Mac/Linux: cp .env.example .env
python server.py
```

Queda en `http://localhost:8000` y el MCP en `http://localhost:8000/mcp`.

En `.env` conviene poner un `SECRET_KEY` (el comando para generarlo viene en el mismo archivo). Sin él el servidor arranca igual, pero las sesiones se pierden cada vez que lo reinicias. `WEBHOOK_URL` es a dónde llega el aviso cuando alguien pide un camión; si no la pones, el pedido se registra pero no le avisa a nadie.

### Pruebas

```bash
pytest -q
```

Están en `tests/`. Revisan la cotización (incluido Guadalajara–Ensenada en seco = 75,000), que un cliente no vea viajes de otra empresa ni datos internos, la pantalla de login y el flujo de OAuth.

## Herramientas

- `mis_cargas(estado)`: las cargas de tu empresa. El estado es opcional ("En tránsito", "Entregado", etc.).
- `rastrear(folio)`: el detalle de una carga. Si el folio no existe o es de otra empresa contesta lo mismo: "No encuentro esa carga en tu cuenta."
- `cotizar(origen, destino, equipo)`: precio por viaje en MXN, sin IVA.
- `pedir_camion(origen, destino, fecha, equipo, producto)`: registra la solicitud, regresa una referencia (SF-0001, SF-0002…) y manda el aviso al webhook.

## Cómo se cotiza

Es la fórmula del reto:

```
precio = promedio de los 3 costos más bajos / (1 - margen), redondeado hacia arriba
```

Está en `quote()` de `logic.py`. Solo toma costos de la misma ruta y el mismo equipo; de cada proveedor usa nada más su costo más reciente, y lo descarta si ya venció (`fecha + vigencia_dias` antes de hoy). Si quedan menos de tres, no da precio y responde que un ejecutivo mandará la cotización.

El margen es un parámetro de la función:

```python
quote(data, "Guadalajara", "Ensenada", "Seco", margen=0.12)
```

Si no se lo pasas, usa la variable de entorno `MARGEN` y, si tampoco está, el 0.12 del JSON. Hay una prueba que lo cambia a 0.20 para comprobar que sí se usa.

## Seguridad

- El usuario se saca del token de OAuth (`current_user()` en `server.py`). Ninguna herramienta recibe el correo ni la empresa como parámetro, así que el modelo no puede pedir datos de otro cliente.
- El filtro por empresa se hace en el servidor, en `visible_trips()` de `logic.py`.
- Cada viaje sale por `public_trip()`, que copia solo los campos permitidos. El bloque `interno` (proveedor y costo) nunca sale, ni los documentos marcados como internos. Tampoco mando `precio_cliente`, para que el asistente no lo confunda con lo que se le paga al transportista.
- La cotización solo regresa el precio final, nunca proveedores ni costos.
- No hay llaves en el repo. Todo va en variables de entorno; `.env` está en `.gitignore` y solo se sube `.env.example`, vacío.

## Publicarlo

El juez prueba desde un celular, así que hace falta una URL pública con https. Hay dos formas sencillas.

**Render.** Sube el repo a GitHub y en render.com crea un Blueprint con él (lee `render.yaml`). Te va a pedir `WEBHOOK_URL`; `SECRET_KEY` la genera Render y `PUBLIC_URL` no hace falta, porque el servidor usa `RENDER_EXTERNAL_URL`. Para comprobar, abre la URL de tu app: tiene que responder `{"ok": true, ...}`.

El plan gratis se duerme a los 15 minutos sin uso y tarda unos 50 segundos en despertar. Si no quieres que pase, programa un GET a la URL cada 10 minutos (por ejemplo con cron-job.org). Aunque se duerma o se reinicie, el conector sigue funcionando sin volver a conectarlo, porque el registro del cliente OAuth y los tokens van firmados con `SECRET_KEY`. Lo único que se reinicia es el contador de referencias SF.

**Túnel desde tu compu.** Corre `python server.py` y en otra terminal:

```bash
cloudflared tunnel --url http://localhost:8000
```

Copia la URL que te da (`https://algo.trycloudflare.com`), ponla como `PUBLIC_URL` en `.env` sin `/mcp` y reinicia el servidor. La URL cambia cada vez que levantas el túnel.

## Webhook

Lo más rápido es webhook.site: copias tu URL y la pones en `WEBHOOK_URL`. También sirve un Incoming Webhook de Slack o de Discord, porque el JSON trae el resumen en `text` (Slack) y en `content` (Discord). Lo que llega se ve más o menos así:

```json
{"referencia": "SF-0001", "empresa": "Agrícola Demo Uno", "ruta": "Hermosillo → Tijuana",
 "fecha": "2026-12-07", "equipo": "Refrigerado", "producto": "Uva de mesa", "text": "SF-0001 · ..."}
```

## Conectarlo en Claude o ChatGPT

En Claude: Configuración, Conectores, Agregar conector personalizado, y pegas `https://<tu-dominio>/mcp`. Te lleva a la pantalla de inicio de sesión de Sunfast; para probar entra con `ana@uno.example` y el código `UNO-DEMO-2026`.

En ChatGPT es parecido: Configuración, Conectores (modo desarrollador), y creas uno con la misma URL y autenticación OAuth.

## Archivos

- `server.py`: el servidor MCP, el OAuth y el envío al webhook.
- `logic.py`: la lógica de negocio (filtro por empresa, cotización y pedidos). No sabe nada de HTTP, por eso es fácil de probar.
- `login.py`, `templates/` y `static/`: la pantalla de inicio de sesión.
- `data/sunfast-demo.json`: los datos de prueba del reto.
- `tests/`: las pruebas.
- `render.yaml` y `Procfile`: para publicar en Render.

Los colores y el logo del login los tomé del material del hackatón. La tipografía es Bricolage Grotesque, con licencia SIL OFL (`static/fonts/OFL.txt`).

Las referencias SF y los códigos de autorización de un solo uso se guardan en memoria, así que se reinician con el servidor.
