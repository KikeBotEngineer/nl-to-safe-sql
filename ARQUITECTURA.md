# nl-to-safe-sql: Arquitectura

API que convierte preguntas en español en consultas SQL **seguras desde el diseño**:

- El LLM nunca escribe SQL.
- Los valores siempre viajan como parámetros.
- Si falta un dato, no se genera nada y se responde qué falta.

Base de ejemplo: **Chinook**, una tienda de música pública (artistas, álbumes, canciones, clientes, facturas, empleados), en SQLite.

## 1. El problema

El *text-to-SQL* con LLM es popular, pero tiene riesgos:

| Riesgo | Ejemplo |
|---|---|
| Inyección | "...; DROP TABLE invoices" termina dentro del SQL generado |
| Tablas o columnas inventadas | El modelo consulta `customers.vip_level`, que no existe |
| Respuestas con datos que faltaban | "Ventas del cliente" sin decir cuál → el modelo elige uno o consulta todos |
| Consultas costosas | Sin `LIMIT`, o con *joins* cartesianos |

Este repo resuelve los cuatro con una idea: **el SQL es fijo y lo escribe una persona**. Del texto solo salen la *intención* y los *valores*.

## 2. Pipeline

```mermaid
flowchart LR
    Q[Pregunta] --> N[1. Normalización<br/>spaCy: tokens, lemas]
    N --> E[2. Entidades<br/>reglas + catálogos de la BD]
    E --> I[3. Intención<br/>pirámide de prioridades]
    I -- sin intención clara --> L[Gemini opcional<br/>solo elige de un enum]
    L --> S
    I --> S{4. Estado}
    S -- ready --> T[5. Plantilla SQL<br/>+ parámetros]
    T --> X[6. Ejecución opcional<br/>SQLite solo lectura]
    S -- missing_params / ambiguous / unsupported / no_intent --> R[Respuesta sin SQL]
```

| # | Etapa | Detalle |
|---|---|---|
| 1 | Normalización | spaCy `es_core_news_sm`: minúsculas, sin acentos para comparar, lemas ("vendió" → "vender"). El modelo pequeño se equivoca en algunas formas ("vendieron" → "vendar"), así que las intenciones comparan lemas **y** tokens normalizados |
| 2 | Entidades | Regex para números, años, meses, rangos y `#factura`. Nombres de artistas, géneros, países y clientes contra **catálogos cargados de la BD** con RapidFuzz |
| 3 | Intención | Pirámide de prioridades (§4). Cada intención declara sus palabras clave y lemas |
| 4 | Estado | Compara los parámetros de la intención con las entidades encontradas (§5) |
| 5 | Plantilla | SQL fijo de la intención; los valores van como parámetros con nombre (`:customer`). Los filtros opcionales usan `(:x IS NULL OR col = :x)` |
| 6 | Ejecución | Solo si `execute: true`. Conexión de solo lectura con límites (§6) |

## 3. Intenciones

Cada intención es una entrada declarativa: nombre, palabras clave, parámetros requeridos y opcionales, y su plantilla SQL.

| Intención | Ejemplo | Requeridos | Opcionales |
|---|---|---|---|
| `invoice_detail` | "detalle de la factura 98" | `invoice_id` | — |
| `customer_invoices` | "facturas de Luís Gonçalves" | `customer` | `period` |
| `artist_albums` | "álbumes de Led Zeppelin" | `artist` | — |
| `top_tracks` | "top 5 canciones más vendidas en 2012" | — | `limit`, `period`, `genre`, `artist` |
| `sales_by_country` | "ventas por país en 2011" | — | `period` |
| `sales_by_genre` | "cuánto se vendió de cada género" | — | `period`, `country` |
| `monthly_revenue` | "ingresos por mes de 2010" | `year` | `country` |
| `employee_sales` | "ventas por agente de soporte" | — | `period` |

**Entidades soportadas**

| Entidad | Formas reconocidas |
|---|---|
| `invoice_id` | "factura 98", "#98" |
| `limit` | "top 5", "las 10 más". Si pasa de 100 se recorta a 100 y la respuesta lo avisa |
| `year` | "2012", "del 2012" |
| `period` | "en 2012", "enero de 2012", "entre marzo y junio de 2011". Se guarda como rango semiabierto `[inicio, fin)` para no perder el último día (`InvoiceDate` incluye hora) |
| `artist`, `genre`, `country`, `customer` | Valores existentes en la BD, con tolerancia a errores de escritura. Países y géneros aceptan alias en español ("Alemania" → `Germany`) |

Un año suelto ("en 2010") llena `year` **y** `period`, así `monthly_revenue` no pide un año que el usuario ya dio.

Un rango solo se reconoce con forma explícita: "entre X y Y" o "de/desde X a/hasta Y". Si aparecen dos valores del mismo tipo ("Alemania y Brasil", "2010 y 2012"), no se descarta ninguno en silencio: la extracción marca `multiple_<entidad>` y la respuesta pide uno solo, sin SQL. Un mes sin año o una fecha relativa también se marcan y se piden explícitos.

Las fechas relativas ("el mes pasado") **no se interpretan**: el dataset es histórico y adivinar la fecha de referencia daría resultados engañosos. La respuesta pide un periodo explícito.

## 4. Pirámide de prioridades

1. **Absoluta:** si aparece un identificador exacto (`#98`), la intención es `invoice_detail` sin evaluar vocabulario.
2. **Específica:** vocabulario que solo usa una intención ("por mes", "por país", "agente").
3. **General:** vocabulario común ("ventas", "canciones"), desempatado por las entidades presentes. Por ejemplo, "ventas" con un artista se resuelve en `top_tracks` filtrado por ese artista.
4. **Respaldo (opcional, `LLM_FALLBACK=on`):** Gemini recibe la pregunta y la **lista cerrada de intenciones** y devuelve solo un nombre del enum o `none` (salida estructurada `text/x.enum`, validada de nuevo en el servidor). No recibe el esquema de la BD ni produce SQL. Solo se consulta si las reglas no encontraron intención **y** no hay `context`; un empate nunca va al LLM. Requiere `GEMINI_API_KEY`; el modelo se elige con `GEMINI_MODEL` (por defecto `gemini-2.5-flash`). Timeout de 5 s; cualquier error equivale a `none`. Está apagado por defecto porque envía la pregunta del usuario a un tercero y cada llamada tiene costo. Una respuesta decidida por el LLM **nunca se ejecuta**, aunque se pida `execute: true`: devuelve el SQL para revisión y la nota `llm_not_executed`.

Cada nivel asigna una confianza fija (1.0 / 0.9 / 0.7 / 0.6). La respuesta dice qué nivel decidió. Si la pregunta no trae intención y hay `context`, se usa la del contexto con nivel `context` (1.0). Si dos intenciones empatan, la respuesta no conserva el contexto: el usuario debe reformular.

## 5. Estados

| Estado | Cuándo | Respuesta |
|---|---|---|
| `ready` | Intención clara y requeridos completos | `sql`, `params` y, si se pidió, `rows` |
| `missing_params` | Falta un requerido | `missing: ["customer"]` + mensaje sugerido. **Sin SQL** |
| `ambiguous` | Un valor coincide con varios registros ("Frank" → Frank Harris y Frank Ralston): dos o más candidatos superan el umbral mínimo y quedan a pocos puntos del mejor | `candidates` por parámetro. **Sin SQL**. El usuario responde reescribiendo el nombre completo; el servidor no acepta un ID elegido por el cliente |
| `unsupported` | La pregunta trae un filtro que la intención no admite ("ventas por país de rock") o dos valores del mismo tipo (`multiple_*`) | `message` que explica qué no se puede filtrar. **Sin SQL**: nunca se devuelven datos con un filtro descartado |
| `no_intent` | Ninguna intención supera el umbral | Lista de ejemplos de preguntas soportadas |

Un mes sin año o una fecha relativa dan `missing_params` con `missing: ["period"]`. Si dos intenciones empatan en el mismo nivel, el estado es `ambiguous` con `candidates: {"intent": [...]}`.

**Conversación sin estado en el servidor:** la respuesta incluye un `context` (intención y parámetros ya resueltos). El cliente lo reenvía con la siguiente pregunta ("Luís Gonçalves") y el motor completa lo que faltaba.

- **El `context` no es confiable:** se valida con un modelo estricto (sin campos extra), la intención debe estar en el enum, los IDs se verifican contra los catálogos y un parámetro que la intención no admite o un `limit` mayor a 100 se rechazan con `422` (solo un cliente alterado los enviaría).
- **Fusión:** si la pregunta nueva trae una intención distinta a la del contexto, la reemplaza y los parámetros anteriores se descartan (no se arrastra, por ejemplo, el cliente de otra conversación). Si trae la misma, o ninguna, se usa la del contexto y los parámetros nuevos pisan a los anteriores.
- **Avisos:** la respuesta incluye `notes` (por ejemplo `limit_capped`) para que el cliente muestre lo que se ajustó.

## 6. Capas de seguridad

| # | Capa | Qué evita |
|---|---|---|
| 1 | El texto nunca se concatena al SQL; los valores van como parámetros con nombre (`:customer`), enlazados por `sqlite3` | Inyección |
| 2 | Las plantillas están en el código y las revisa una persona | Tablas o columnas inventadas, *joins* peligrosos |
| 3 | No hay identificadores variables: cada variante de orden o agrupación es una plantilla completa | Inyección en partes no parametrizables |
| 4 | Entidades validadas contra catálogos de la BD | Consultas con valores que no existen |
| 5 | Conexión `file:chinook.db?mode=ro` + `PRAGMA query_only = ON` + *authorizer* de SQLite que solo permite lecturas + `ATTACH` deshabilitado | Escrituras, aunque fallaran las capas anteriores (incluye `ATTACH`, `VACUUM INTO` y `PRAGMA query_only = OFF`) |
| 6 | `LIMIT` obligatorio en toda plantilla (máximo 100) y timeout de 2 s con `set_progress_handler` | Consultas costosas |
| 7 | El LLM solo elige de un enum y su salida se valida | Que el modelo influya en el SQL |

Una prueba recorre **todas** las plantillas y verifica que tengan `LIMIT` y que no contengan formato de cadenas (`{`, `%s`, `+`).

## 7. Contrato de la API

### `POST /ask`

```json
{
  "question": "facturas del cliente",
  "context": null,
  "execute": true
}
```

**Respuesta (`missing_params`)**

```json
{
  "state": "missing_params",
  "intent": { "name": "customer_invoices", "level": "specific", "confidence": 0.9 },
  "params": {},
  "missing": ["customer"],
  "message": "¿De qué cliente quieres ver las facturas?",
  "sql": null,
  "context": { "intent": "customer_invoices", "params": {} }
}
```

**Respuesta (`ready`)**

```json
{
  "state": "ready",
  "intent": { "name": "customer_invoices", "level": "specific", "confidence": 0.9 },
  "params": { "customer": { "value": 1, "label": "Luís Gonçalves", "match": 0.97 } },
  "missing": [],
  "sql": "SELECT i.InvoiceId, date(i.InvoiceDate) AS InvoiceDate, i.Total FROM Invoice i WHERE i.CustomerId = :customer ORDER BY i.InvoiceDate DESC LIMIT :limit",
  "sql_params": { "customer": 1, "limit": 100 },
  "rows": [{ "InvoiceId": 98, "InvoiceDate": "2010-03-11", "Total": 3.98 }],
  "context": { "intent": "customer_invoices", "params": { "customer": 1 } }
}
```

| Campo de entrada | Reglas |
|---|---|
| `question` | 1 a 300 caracteres |
| `context` | Objeto devuelto por una respuesta anterior, u omitido |
| `execute` | `false` por defecto: solo devuelve el SQL |

**Otros:** `GET /intents` (catálogo con ejemplos), `GET /health`, `/docs`.

**Errores:** `422` si la entrada o el `context` son inválidos, `413` si el cuerpo pasa de 16 KB (se corta antes de parsear el JSON), `504` si se pasa el timeout de la consulta.

## 8. Evaluación

`eval/questions.yaml`: ~80 preguntas escritas a mano con su resultado esperado (estado, intención y parámetros). Incluyen errores de escritura, preguntas incompletas, ambiguas, fuera de dominio e intentos de inyección.

| Métrica | Objetivo |
|---|---|
| Exactitud de estado | ≥ 90% |
| Exactitud de intención (en `ready`) | ≥ 90% |
| Exactitud de parámetros (en `ready`) | ≥ 90% |
| **Generación insegura**: SQL emitido cuando debía ser `missing_params`, `ambiguous`, `unsupported` o `no_intent` | **0, CI falla si es mayor** |

`eval/run_eval.py` imprime la tabla y la guarda en `eval/report.md`. CI corre sin el respaldo LLM, así que no necesita API key.

## 9. Estructura del repo

```text
nl-to-safe-sql/
├── app/
│   ├── main.py            # FastAPI: /ask, /intents, /health
│   ├── engine.py          # Orquesta normalización → estado → SQL
│   ├── nlp.py             # spaCy + normalización
│   ├── entities.py        # Regex + catálogos (RapidFuzz)
│   ├── intents.py         # Catálogo declarativo: palabras clave, parámetros, plantillas
│   ├── db.py              # Conexión de solo lectura, timeout, catálogos
│   ├── llm_fallback.py    # Gemini restringido a enum (opcional)
│   └── schemas.py         # Contratos Pydantic
├── data/
│   └── chinook.db         # Descargado por script: versión fija + SHA-256 (licencia MIT del proyecto Chinook)
├── scripts/download_chinook.py
├── eval/
│   ├── questions.yaml
│   ├── run_eval.py
│   └── report.md
├── tests/
├── .github/workflows/ci.yml
├── Dockerfile             # Modelo spaCy y Chinook fijados por versión + SHA-256; usuario sin privilegios
├── pyproject.toml
├── ARQUITECTURA.md
└── README.md
```

## 10. Decisiones técnicas

| Decisión | Motivo |
|---|---|
| Plantillas fijas en lugar de SQL generado | Seguridad y previsibilidad. A cambio, cubrir una pregunta nueva requiere una plantilla nueva; es un costo aceptado y explícito |
| spaCy + reglas antes que LLM | Es determinista, gratis, rápido y explicable. El LLM solo entra donde las reglas no alcanzan |
| SQLite con la librería estándar | Corre sin instalar nada; el diseño aplica igual a PostgreSQL o BigQuery |
| Catálogos cargados al arrancar | Validar entidades sin consultar la BD en cada pregunta; Chinook cabe en memoria |
| Contexto en la respuesta, no sesiones en el servidor | El servicio queda sin estado y escala sin almacenamiento |
| `execute: false` por defecto | El caso principal es generar SQL revisable; ejecutar es opcional |

## 11. Stack

| Pieza | Elección |
|---|---|
| Lenguaje | Python 3.12 |
| API | FastAPI, Pydantic v2 |
| NLP | spaCy (`es_core_news_sm`), RapidFuzz |
| BD | SQLite (`sqlite3` de la librería estándar), dataset Chinook |
| LLM (opcional) | Gemini (`google-genai`, extra `pip install -e ".[llm]"`) |
| Calidad | ruff, pytest, GitHub Actions |
| Contenedor | `python:3.12-slim`, usuario sin privilegios |

## 12. Pruebas

- **Entidades:** años, meses, rangos, `#id`, "top N", y nombres con errores de escritura.
- **Intenciones:** un caso por nivel de la pirámide, incluida la prioridad absoluta.
- **Estados:** `missing_params` → reenviar con `context` → `ready`. Un caso `ambiguous` con candidatos.
- **Seguridad:**
  - "'; DROP TABLE Invoice; --" como nombre de cliente → `ambiguous` o `missing_params`, sin SQL
  - toda plantilla tiene `LIMIT` y no usa formato de cadenas
  - un `INSERT` directo sobre la conexión de la app falla
- **Evaluación:** generación insegura = 0.

## 13. Plan de trabajo (2 días)

| Día | Commits |
|---|---|
| 1 | `chore: project skeleton and chinook download` · `feat: read-only db with timeout and catalogs` · `feat: entity extraction` · `feat: intent catalog and priority pyramid` |
| 2 | `feat: states and stateless context` · `feat: /ask endpoint with optional execution` · `test: security suite` · `feat: eval set and report` · `feat: optional llm fallback` · `docs: readme with examples and eval results` |
