"""Etapa 3: catálogo de intenciones (SQL fijo) y pirámide de prioridades."""
import re

from app import nlp

MAX_LIMIT = 100
LEVELS = {"absolute": 1.0, "specific": 0.9, "general": 0.7}

# Filtro de periodo semiabierto [start, end): InvoiceDate es TEXT 'YYYY-MM-DD 00:00:00'.
# El país sale de Customer.Country (misma columna que el catálogo; coincide con
# Invoice.BillingCountry en toda la BD).
INTENTS = {
    "invoice_detail": {
        "examples": ["detalle de la factura 98", "qué canciones tiene la factura 98"],
        # "factura N" también es específica, pero solo con invoice_id (ver detect)
        "specific": ["detalle", "detalles"],
        "general": ["factura", "facturas"],
        "required": {"invoice_id"},
        "optional": set(),
        "missing_message": {"invoice_id": "¿De qué factura quieres ver el detalle?"},
        "default_limit": 100,
        "sql": """SELECT il.InvoiceLineId, t.Name AS Track, ar.Name AS Artist, il.UnitPrice,
  il.Quantity, ROUND(il.UnitPrice * il.Quantity, 2) AS LineTotal
FROM InvoiceLine il
JOIN Track t ON t.TrackId = il.TrackId
LEFT JOIN Album al ON al.AlbumId = t.AlbumId
LEFT JOIN Artist ar ON ar.ArtistId = al.ArtistId
WHERE il.InvoiceId = :invoice_id
ORDER BY il.InvoiceLineId
LIMIT :limit""",
    },
    "customer_invoices": {
        "examples": ["facturas de Luís Gonçalves", "compras de Helena Holý en 2011"],
        "specific": [
            "facturas de", "facturas del", "factura de", "factura del", "compras de", "compras del",
        ],
        "general": ["facturas", "factura", "compras", "compra", "comprado", "compro"],
        "required": {"customer"},
        "optional": {"period"},
        "missing_message": {"customer": "¿De qué cliente quieres ver las facturas?"},
        "default_limit": 100,
        "sql": """SELECT i.InvoiceId, date(i.InvoiceDate) AS InvoiceDate, i.Total
FROM Invoice i
WHERE i.CustomerId = :customer
  AND (:start IS NULL OR i.InvoiceDate >= :start)
  AND (:end IS NULL OR i.InvoiceDate < :end)
ORDER BY i.InvoiceDate DESC, i.InvoiceId DESC
LIMIT :limit""",
    },
    "artist_albums": {
        "examples": ["álbumes de Led Zeppelin", "qué discos tiene Queen"],
        "specific": ["albumes", "album", "discos", "disco"],
        "general": [],
        "required": {"artist"},
        "optional": set(),
        "missing_message": {"artist": "¿De qué artista quieres ver los álbumes?"},
        "default_limit": 100,
        "sql": """SELECT al.AlbumId, al.Title, COUNT(t.TrackId) AS Tracks
FROM Album al
LEFT JOIN Track t ON t.AlbumId = al.AlbumId
WHERE al.ArtistId = :artist
GROUP BY al.AlbumId, al.Title
ORDER BY al.Title, al.AlbumId
LIMIT :limit""",
    },
    "top_tracks": {
        "examples": [
            "top 5 canciones más vendidas en 2012",
            "las canciones más populares de Led Zeppelin",
            "top 10 canciones de rock",
        ],
        # "mas vendidos" (masculino) queda fuera: "generos mas vendidos" es sales_by_genre
        "specific": ["top", "mas vendidas", "mas populares", "mas escuchadas"],
        "general": ["canciones", "cancion", "temas", "tema"],
        "required": set(),
        "optional": {"period", "genre", "artist"},
        "missing_message": {},
        "default_limit": 10,
        "sql": """SELECT t.TrackId, t.Name AS Track, ar.Name AS Artist,
  SUM(il.Quantity) AS Units, ROUND(SUM(il.UnitPrice * il.Quantity), 2) AS Revenue
FROM InvoiceLine il
JOIN Invoice i ON i.InvoiceId = il.InvoiceId
JOIN Track t ON t.TrackId = il.TrackId
LEFT JOIN Album al ON al.AlbumId = t.AlbumId
LEFT JOIN Artist ar ON ar.ArtistId = al.ArtistId
WHERE (:artist IS NULL OR al.ArtistId = :artist)
  AND (:genre IS NULL OR t.GenreId = :genre)
  AND (:start IS NULL OR i.InvoiceDate >= :start)
  AND (:end IS NULL OR i.InvoiceDate < :end)
GROUP BY t.TrackId, t.Name, ar.Name
ORDER BY Units DESC, Revenue DESC, t.TrackId
LIMIT :limit""",
    },
    "sales_by_country": {
        "examples": ["ventas por país en 2011", "cuánto se vendió en cada país"],
        "specific": ["por pais", "cada pais", "paises"],
        "general": [],
        "required": set(),
        "optional": {"period"},
        "missing_message": {},
        "default_limit": 100,
        "sql": """SELECT c.Country, COUNT(i.InvoiceId) AS Invoices,
  ROUND(SUM(i.Total), 2) AS Revenue
FROM Invoice i
JOIN Customer c ON c.CustomerId = i.CustomerId
WHERE (:start IS NULL OR i.InvoiceDate >= :start)
  AND (:end IS NULL OR i.InvoiceDate < :end)
GROUP BY c.Country
ORDER BY Revenue DESC, c.Country
LIMIT :limit""",
    },
    "sales_by_genre": {
        "examples": ["cuánto se vendió de cada género", "ventas por género en Alemania"],
        "specific": ["por genero", "cada genero", "generos"],
        "general": [],
        "required": set(),
        "optional": {"period", "country"},
        "missing_message": {},
        "default_limit": 100,
        "sql": """SELECT g.Name AS Genre, SUM(il.Quantity) AS Units,
  ROUND(SUM(il.UnitPrice * il.Quantity), 2) AS Revenue
FROM InvoiceLine il
JOIN Invoice i ON i.InvoiceId = il.InvoiceId
JOIN Customer c ON c.CustomerId = i.CustomerId
JOIN Track t ON t.TrackId = il.TrackId
JOIN Genre g ON g.GenreId = t.GenreId
WHERE (:country IS NULL OR c.Country = :country)
  AND (:start IS NULL OR i.InvoiceDate >= :start)
  AND (:end IS NULL OR i.InvoiceDate < :end)
GROUP BY g.GenreId, g.Name
ORDER BY Revenue DESC, g.Name
LIMIT :limit""",
    },
    "monthly_revenue": {
        "examples": ["ingresos por mes de 2010", "ventas mensuales de 2011 en Brasil"],
        "specific": ["por mes", "mensual", "mensuales", "cada mes", "mes a mes"],
        "general": [],
        "required": {"year"},
        "optional": {"country"},
        "missing_message": {"year": "¿De qué año quieres ver los ingresos mensuales?"},
        "default_limit": 100,
        "sql": """SELECT substr(i.InvoiceDate, 1, 7) AS Month, COUNT(i.InvoiceId) AS Invoices,
  ROUND(SUM(i.Total), 2) AS Revenue
FROM Invoice i
JOIN Customer c ON c.CustomerId = i.CustomerId
WHERE (:country IS NULL OR c.Country = :country)
  AND (:start IS NULL OR i.InvoiceDate >= :start)
  AND (:end IS NULL OR i.InvoiceDate < :end)
GROUP BY Month
ORDER BY Month
LIMIT :limit""",
    },
    "employee_sales": {
        "examples": ["ventas por agente de soporte", "cuánto vendió cada empleado en 2012"],
        "specific": [
            "agente", "agentes", "empleado", "empleados", "vendedor", "vendedores",
            "representante", "representantes",
        ],
        "general": [],
        "required": set(),
        "optional": {"period"},
        "missing_message": {},
        "default_limit": 100,
        "sql": """SELECT e.EmployeeId, e.FirstName || ' ' || e.LastName AS Employee,
  COUNT(i.InvoiceId) AS Invoices, ROUND(SUM(i.Total), 2) AS Revenue
FROM Employee e
JOIN Customer c ON c.SupportRepId = e.EmployeeId
JOIN Invoice i ON i.CustomerId = c.CustomerId
WHERE (:start IS NULL OR i.InvoiceDate >= :start)
  AND (:end IS NULL OR i.InvoiceDate < :end)
GROUP BY e.EmployeeId, e.FirstName, e.LastName
ORDER BY Revenue DESC, e.EmployeeId
LIMIT :limit""",
    },
}

# Vocabulario general común (formas normalizadas y lemas de spaCy, p. ej. "vendar").
_COMMON = (
    "ventas venta vender vendar vendio vendieron vendido vendidos vendida vendidas vendi "
    "ingresos ingreso facturacion facturado"
)


def accepted(name: str) -> set[str]:
    i = INTENTS[name]
    out = i["required"] | i["optional"] | {"limit"}
    if out & {"year", "period"}:  # un año suelto llena ambos (§3): van juntos
        out |= {"year", "period"}
    return out


def bind(name: str, params: dict) -> dict:
    """Parámetros con nombre de la plantilla: todos presentes (None si faltan), sin extras."""
    intent = INTENTS[name]
    start, end = (params.get("period") or [None, None])[:2]
    if start is None and params.get("year"):
        start, end = f"{params['year']}-01-01", f"{params['year'] + 1}-01-01"
    values = {
        "customer": params.get("customer"), "artist": params.get("artist"),
        "genre": params.get("genre"), "country": params.get("country"),
        "invoice_id": params.get("invoice_id"), "start": start, "end": end,
        "limit": min(params.get("limit") or intent["default_limit"], MAX_LIMIT),
    }
    return {k: values[k] for k in re.findall(r":([a-z_]+)", intent["sql"])}


def _has(text: str, phrase: str) -> bool:
    return f" {phrase} " in f" {text} "


def _hits(texts, phrases):
    return any(_has(t, p) for t in texts for p in phrases)


def detect(question: str, entities: dict) -> dict | None:
    texts = [nlp.normalize(question), " ".join(nlp.lemmas(question))]
    if "invoice_hash" in entities.get("notes", []):
        return {"name": "invoice_detail", "level": "absolute", "confidence": LEVELS["absolute"]}

    spec = [n for n, i in INTENTS.items() if _hits(texts, i["specific"])]
    if "invoice_id" in entities and "invoice_detail" not in spec and _hits(
        texts, ["factura", "facturas"]
    ):
        spec.append("invoice_detail")
    if len(spec) == 1:
        return {"name": spec[0], "level": "specific", "confidence": LEVELS["specific"]}
    if spec:
        return {"tie": spec, "level": "specific", "confidence": LEVELS["specific"]}

    vocab = [*_COMMON.split()] + [w for i in INTENTS.values() for w in i["general"]]
    if not _hits(texts, vocab):
        return None
    if "invoice_id" in entities:
        name = "invoice_detail"
    elif "customer" in entities:
        name = "customer_invoices"
    elif "artist" in entities or "genre" in entities:
        name = "top_tracks"
    elif "country" in entities:
        name = "sales_by_genre"
    elif _hits(texts, INTENTS["top_tracks"]["general"]):
        name = "top_tracks"
    else:
        return None
    return {"name": name, "level": "general", "confidence": LEVELS["general"]}
