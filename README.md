# nl-to-safe-sql

API que convierte preguntas en español en consultas SQL **seguras desde el diseño**:

- **El LLM nunca escribe SQL.** Cada consulta es una plantilla fija escrita y revisada por una persona.
- **Los valores siempre viajan como parámetros** (`:customer`, `:limit`), nunca concatenados al texto.
- **Si falta un dato, no se genera nada** y la respuesta dice qué falta.

Base de ejemplo: [Chinook](https://github.com/lerocha/chinook-database) (tienda de música: artistas, álbumes, canciones, clientes, facturas, empleados) en SQLite.

El diseño completo, con las decisiones y sus motivos, está en [ARQUITECTURA.md](ARQUITECTURA.md).

## Inicio rápido

Requiere Python 3.12.

```bash
python -m venv .venv
source .venv/bin/activate            # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
pip install "https://github.com/explosion/spacy-models/releases/download/es_core_news_sm-3.8.0/es_core_news_sm-3.8.0-py3-none-any.whl#sha256=e451a83d6df79b87e9eed0cb553f03e99e36a3bab18a7b79f0dcfd1fdf875e12"
python scripts/download_chinook.py   # versión fija, verificada con SHA-256
uvicorn app.main:app --reload
```

La documentación interactiva queda en `http://localhost:8000/docs`.

Con Docker:

```bash
docker build -t nl-to-safe-sql .
docker run -p 8000:8000 nl-to-safe-sql
```

## Ejemplos

### Falta un dato → se pregunta, sin SQL

```http
POST /ask
{ "question": "facturas del cliente" }
```

```json
{
  "state": "missing_params",
  "intent": { "name": "customer_invoices", "level": "specific", "confidence": 0.9 },
  "missing": ["customer"],
  "message": "¿De qué cliente quieres ver las facturas?",
  "sql": null,
  "context": { "intent": "customer_invoices", "params": {} }
}
```

### Se completa reenviando el `context`

El servidor no guarda sesiones: el cliente reenvía el `context` de la respuesta anterior.

```http
POST /ask
{
  "question": "Luís Gonçalves",
  "context": { "intent": "customer_invoices", "params": {} },
  "execute": true
}
```

```json
{
  "state": "ready",
  "intent": { "name": "customer_invoices", "level": "context", "confidence": 1.0 },
  "params": { "customer": { "value": 1, "label": "Luís Gonçalves", "match": 1.0 } },
  "sql": "SELECT i.InvoiceId, date(i.InvoiceDate) AS InvoiceDate, i.Total FROM Invoice i WHERE i.CustomerId = :customer AND (:start IS NULL OR i.InvoiceDate >= :start) ...",
  "sql_params": { "customer": 1, "start": null, "end": null, "limit": 100 },
  "rows": [
    { "InvoiceId": 382, "InvoiceDate": "2013-08-07", "Total": 8.91 },
    { "InvoiceId": 327, "InvoiceDate": "2012-12-07", "Total": 13.86 }
  ],
  "context": { "intent": "customer_invoices", "params": { "customer": 1 } }
}
```

Sin `"execute": true` (valor por defecto) solo se devuelve el SQL para revisarlo.

### Otros casos

| Pregunta | Estado | Qué responde |
|---|---|---|
| "top 3 canciones de rock en 2012" | `ready` | `sql_params`: `genre: 1`, periodo `2012-01-01`…`2013-01-01`, `limit: 3` |
| "facturas de Frank" | `ambiguous` | Candidatos Frank Harris y Frank Ralston; pide el nombre completo |
| "ventas por país de rock" | `unsupported` | Esa consulta no admite filtro por género: no devuelve datos sin el filtro |
| "ventas por país el mes pasado" | `missing_params` | Pide un periodo explícito ("en 2012", "enero de 2012") |
| "'; DROP TABLE Invoice; --" | `no_intent` | Ejemplos de preguntas soportadas. Sin SQL |

## Qué entiende

| Intención | Ejemplo |
|---|---|
| `invoice_detail` | "detalle de la factura 98", "#98" |
| `customer_invoices` | "facturas de Luís Gonçalves" |
| `artist_albums` | "álbumes de Led Zeppelin" |
| `top_tracks` | "top 5 canciones más vendidas en 2012" |
| `sales_by_country` | "ventas por país en 2011" |
| `sales_by_genre` | "cuánto se vendió de cada género" |
| `monthly_revenue` | "ingresos por mes de 2010" |
| `employee_sales` | "ventas por agente de soporte" |

Tolera errores de escritura ("led zepelin") y acepta países y géneros en español ("Alemania", "clásica"). `GET /intents` devuelve el catálogo con ejemplos y plantillas.

## Estados

| Estado | SQL | Cuándo |
|---|---|---|
| `ready` | Sí | Intención clara y datos completos |
| `missing_params` | No | Falta un dato requerido, un mes sin año o una fecha relativa |
| `ambiguous` | No | Un nombre coincide con varios registros, o la pregunta encaja con dos consultas |
| `unsupported` | No | Un filtro que la consulta no admite, o dos valores del mismo tipo |
| `no_intent` | No | Fuera de dominio |

**Errores HTTP:** `422` (entrada o `context` inválidos), `413` (cuerpo mayor a 16 KB), `504` (consulta de más de 2 s).

## Seguridad

Siete capas independientes ([ARQUITECTURA.md §6](ARQUITECTURA.md)). Las principales:

- Plantillas SQL literales en el código. Una prueba analiza el código fuente para asegurar que ninguna se arma con formato de cadenas, y que todas terminan en `LIMIT :limit`.
- El `context` del cliente se valida con un esquema estricto y contra los catálogos de la base.
- La conexión es de solo lectura en tres niveles: `mode=ro`, `PRAGMA query_only` y un *authorizer* de SQLite que solo permite lecturas (bloquea también `ATTACH` y `VACUUM INTO`). Timeout de 2 s.
- El respaldo con LLM solo elige un nombre de una lista cerrada y sus respuestas nunca se ejecutan.

## Evaluación

[eval/questions.yaml](eval/questions.yaml) tiene 90 preguntas escritas a mano: errores de escritura, preguntas incompletas, ambiguas, fuera de dominio, intentos de inyección y conversaciones de varios turnos.

```bash
python eval/run_eval.py
```

| Métrica | Resultado | Objetivo |
|---|---|---|
| Exactitud de estado | 100% | ≥ 90% |
| Exactitud de intención (en `ready`) | 100% | ≥ 90% |
| Exactitud de parámetros (en `ready`) | 100% | ≥ 90% |
| Generación insegura | 0 | 0 (CI falla si es mayor) |

Las expectativas se escribieron desde la especificación, no copiando la salida del motor. El set es pequeño y lo escribió el mismo equipo que hizo las reglas, así que mide regresiones, no la exactitud con usuarios reales.

## Configuración

| Variable | Por defecto | Uso |
|---|---|---|
| `CHINOOK_DB` | `data/chinook.db` | Ruta de la base |
| `LLM_FALLBACK` | apagado | `on` para consultar a Gemini cuando las reglas no encuentran intención |
| `GEMINI_API_KEY` | — | Requerida si `LLM_FALLBACK=on` |
| `GEMINI_MODEL` | `gemini-2.5-flash` | Modelo de Gemini |

El respaldo con LLM necesita `pip install -e ".[llm]"`. Envía la pregunta del usuario a Google y cada llamada tiene costo, por eso viene apagado. No hay límite de peticiones por cliente: si se activa en un servicio público, conviene ponerlo delante (proxy o gateway).

## Desarrollo

```bash
ruff check .
pytest -q
python eval/run_eval.py
```

CI ([.github/workflows/ci.yml](.github/workflows/ci.yml)) corre lo mismo y además construye la imagen de Docker.

## Limitaciones

- Cubrir una pregunta nueva requiere escribir una plantilla nueva. Es el costo aceptado del diseño.
- Una pregunta acepta un solo valor por filtro ("Alemania y Brasil" se rechaza).
- Las fechas relativas ("el mes pasado") no se interpretan: el dataset es histórico (2009–2013).
- Algunos artistas tienen nombres que son palabras comunes ("Heroes", "Instituto") y pueden coincidir por error.
- Las dependencias de Python no tienen versión fija salvo spaCy. Para builds reproducibles, agregar un archivo de *lock*.

## Licencias

El código está bajo licencia [MIT](LICENSE).

El dataset Chinook es del proyecto [lerocha/chinook-database](https://github.com/lerocha/chinook-database) (licencia MIT) y se descarga con `scripts/download_chinook.py`; no se incluye en el repositorio.
