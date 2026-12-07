import re

import pytest

from app import db, entities
from app.intents import INTENTS, accepted, bind, detect

if not db.Path(db.DB_PATH).is_file():
    pytest.skip(
        "data/chinook.db no existe: ejecuta scripts/download_chinook.py", allow_module_level=True
    )

CATALOGS = db.load_catalogs()


def d(q):
    return detect(q, entities.extract(q, CATALOGS))


def test_absolute_beats_vocabulary():
    r = d("#98 ventas por país")
    assert r == {"name": "invoice_detail", "level": "absolute", "confidence": 1.0}


def test_specific_level():
    r = d("ventas por mes de 2010")
    assert r == {"name": "monthly_revenue", "level": "specific", "confidence": 0.9}
    assert d("ventas del agente de soporte")["name"] == "employee_sales"
    assert d("detalle de la factura 98")["name"] == "invoice_detail"
    assert d("facturas de Luís Gonçalves")["name"] == "customer_invoices"


def test_general_level_tiebreak_by_entity():
    r = d("ventas de Led Zeppelin")
    assert r == {"name": "top_tracks", "level": "general", "confidence": 0.7}
    assert d("ventas de Alemania")["name"] == "sales_by_genre"
    assert d("ventas de rock")["name"] == "top_tracks"
    assert d("ventas de Luís Gonçalves")["name"] == "customer_invoices"
    assert d("canciones")["name"] == "top_tracks"


def test_vendieron_phrasing():
    assert d("qué se vendieron de Led Zeppelin")["name"] == "top_tracks"
    assert d("lo que vendió Queen")["name"] == "top_tracks"


def test_tie():
    r = d("ventas por país y por género")
    assert r["level"] == "specific" and sorted(r["tie"]) == ["sales_by_country", "sales_by_genre"]


@pytest.mark.parametrize("q", ["Luís Gonçalves", "¿qué hora es?", "ventas en 2011", "hola"])
def test_none(q):
    assert d(q) is None


@pytest.mark.parametrize(
    "name,q", [(n, q) for n, i in INTENTS.items() for q in i["examples"]]
)
def test_examples(name, q):
    assert d(q)["name"] == name


def test_accepted():
    assert accepted("top_tracks") == {"period", "year", "genre", "artist", "limit"}
    assert accepted("invoice_detail") == {"invoice_id", "limit"}


FULL = {
    "artist": 22, "genre": 1, "country": "Germany", "customer": 1, "invoice_id": 98,
    "period": ["2011-01-01", "2012-01-01"], "year": 2010, "limit": 7,
}
REQUIRED_VALUES = {k: FULL[k] for k in ("customer", "artist", "invoice_id", "year")}


@pytest.mark.parametrize("name", INTENTS)
def test_template_safety(name):
    sql = INTENTS[name]["sql"]
    assert sql.endswith("LIMIT :limit")
    assert not set("{}%+?;") & set(sql)
    assert set(bind(name, {})) == set(re.findall(r":([a-z_]+)", sql))
    assert bind(name, {"limit": 500})["limit"] == 100


@pytest.mark.parametrize("name", INTENTS)
def test_template_runs(name):
    i = INTENTS[name]
    only_required = {k: v for k, v in REQUIRED_VALUES.items() if k in i["required"]}
    for params in (only_required, {k: FULL[k] for k in accepted(name) | {"year"}}):
        p = bind(name, params)
        rows = db.run(i["sql"], p)
        assert len(rows) <= p["limit"]


def test_bind_year_and_default_limit():
    p = bind("monthly_revenue", {"year": 2010})
    assert (p["start"], p["end"], p["limit"]) == ("2010-01-01", "2011-01-01", 100)
    assert bind("top_tracks", {})["limit"] == 10
    assert bind("monthly_revenue", {"year": 2010, "period": ["2010-03-01", "2010-05-01"]})[
        "end"] == "2010-05-01"


def one(sql, *args):
    return db.run(sql, list(args))[0]


def test_monthly_revenue_matches_total():
    rows = db.run(INTENTS["monthly_revenue"]["sql"], bind("monthly_revenue", {"year": 2010}))
    exp = one("SELECT ROUND(SUM(Total), 2) AS t FROM Invoice WHERE InvoiceDate LIKE '2010-%'")
    assert len(rows) == 12 and round(sum(r["Revenue"] for r in rows), 2) == exp["t"]


def test_invoice_detail_sums_to_total():
    rows = db.run(INTENTS["invoice_detail"]["sql"], bind("invoice_detail", {"invoice_id": 98}))
    total = one("SELECT Total AS t FROM Invoice WHERE InvoiceId = 98")["t"]
    assert round(sum(r["LineTotal"] for r in rows), 2) == total


def test_country_and_genre_totals():
    rows = db.run(INTENTS["sales_by_country"]["sql"], bind("sales_by_country", {}))
    assert round(sum(r["Revenue"] for r in rows), 2) == one(
        "SELECT ROUND(SUM(Total), 2) AS t FROM Invoice")["t"]
    g = db.run(INTENTS["sales_by_genre"]["sql"], bind("sales_by_genre", {"country": "Germany"}))
    exp = one(
        "SELECT ROUND(SUM(il.UnitPrice * il.Quantity), 2) AS t FROM InvoiceLine il "
        "JOIN Invoice i USING (InvoiceId) WHERE i.BillingCountry = 'Germany'")["t"]
    assert round(sum(r["Revenue"] for r in g), 2) == exp


def test_year_and_period_travel_together():
    for name in INTENTS:
        acc = accepted(name)
        assert ("year" in acc) == ("period" in acc), name


def test_detail_without_number_still_detects_intent():
    q = "detalle de la factura"
    r = detect(q, entities.extract(q, CATALOGS))
    assert r["name"] == "invoice_detail" and r["level"] == "specific"


def test_genres_best_sellers_is_not_a_tie():
    q = "géneros más vendidos"
    assert detect(q, entities.extract(q, CATALOGS))["name"] == "sales_by_genre"
