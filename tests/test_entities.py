import pytest

from app import db, entities, nlp

if not db.Path(db.DB_PATH).is_file():
    pytest.skip(
        "data/chinook.db no existe: ejecuta scripts/download_chinook.py", allow_module_level=True
    )

CATALOGS = db.load_catalogs()
CATALOG_KEYS = ("artist", "genre", "country", "customer")


def ex(q):
    return entities.extract(q, CATALOGS)


def test_invoice():
    r = ex("detalle de la #98")
    assert r["invoice_id"] == 98 and "invoice_hash" in r["notes"]
    for q in ("factura 98", "factura número 98", "factura no. 98", "factura nro 98"):
        r = ex(q)
        assert r["invoice_id"] == 98 and "invoice_hash" not in r["notes"]


def test_limit():
    assert ex("top 5 canciones")["limit"] == 5
    assert ex("las 10 más vendidas")["limit"] == 10
    r = ex("top 500")
    assert r["limit"] == 100 and "limit_capped" in r["notes"]
    assert "limit" not in ex("top 0")


def test_year_and_period():
    r = ex("ventas en 2012")
    assert r["year"] == 2012 and r["period"]["value"] == ["2012-01-01", "2013-01-01"]
    r = ex("enero de 2012")
    assert r["period"]["value"] == ["2012-01-01", "2012-02-01"] and r["year"] == 2012
    r = ex("entre marzo y junio de 2011")
    assert r["period"]["value"] == ["2011-03-01", "2011-07-01"] and r["year"] == 2011
    r = ex("de marzo a junio de 2011")
    assert r["period"]["value"] == ["2011-03-01", "2011-07-01"]
    assert ex("diciembre de 2012")["period"]["value"] == ["2012-12-01", "2013-01-01"]
    assert ex("setiembre de 2010")["period"]["value"][0] == "2010-09-01"
    r = ex("entre 2010 y 2012")
    assert r["period"]["value"] == ["2010-01-01", "2013-01-01"] and "year" not in r


def test_missing_and_relative_dates():
    r = ex("ventas de enero")
    assert "period" not in r and "period_needs_year" in r["notes"]
    for q in ("el mes pasado", "este año", "ayer", "último trimestre", "recientemente"):
        r = ex(q)
        assert "relative_date" in r["notes"] and "period" not in r


def test_numbers_consumed_once():
    r = ex("top 5 canciones de 2012")
    assert r["limit"] == 5 and r["year"] == 2012
    r = ex("factura 2010")
    assert r["invoice_id"] == 2010 and "year" not in r and "period" not in r


def test_artist():
    assert ex("led zepelin")["artist"]["label"] == "Led Zeppelin"
    r = ex("álbumes de Led Zeppelin")["artist"]
    assert r["label"] == "Led Zeppelin" and r["match"] == 1.0
    assert ex("canciones de AC/DC")["artist"]["label"] == "AC/DC"
    assert ex("álbumes de U2")["artist"]["label"] == "U2"


def test_country_genre():
    r = ex("ventas en Alemania")["country"]
    assert r == {"value": "Germany", "label": "Germany", "match": 1.0}
    assert ex("ventas en Brasil")["country"]["value"] == "Brazil"
    assert ex("clientes de Estados Unidos")["country"]["value"] == "USA"
    assert ex("ventas de rock")["genre"]["label"] == "Rock"
    assert ex("música clásica")["genre"]["label"] == "Classical"


def test_customer():
    for q in ("facturas de Luís Gonçalves", "facturas de luis goncalves"):
        assert ex(q)["customer"]["label"] == "Luís Gonçalves"
    c = ex("facturas de Frank")["customer"]["candidates"]
    assert {x["label"] for x in c} == {"Frank Harris", "Frank Ralston"}
    c = ex("facturas de Luis")["customer"]["candidates"]
    assert {x["label"] for x in c} == {"Luís Gonçalves", "Luis Rojas"}


@pytest.mark.parametrize("q", [
    "'; DROP TABLE Invoice; --",
    "qué canciones se vendieron más",
    "cuánto se vendió de cada género",
    "ventas por país en 2011",
    "ingresos por mes de 2010",
    "quiero que me des la lista de los que compraron",
    "el mayor número de pistas que se pueden cantar",
    "ventas por agente de soporte",
])
def test_no_spurious_catalog_entities(q):
    r = ex(q)
    assert not [k for k in CATALOG_KEYS if k in r], r


def test_nlp():
    assert nlp.normalize("Luís Gonçalves, #98!") == "luis goncalves #98"
    assert nlp.normalize("  Bjørn   Hansen ") == "bjorn hansen"
    # es_core_news_sm 3.8.0 lematiza "vendieron" como "vendar" (error del modelo)
    assert nlp.lemmas("¿Qué se vendió más?") == ["que", "el", "vender", "mas"]


@pytest.mark.parametrize("q, kind", [
    ("ventas en Alemania y Brasil", "country"),
    ("ventas de 2010 y 2012", "period"),
    ("ventas de enero y marzo de 2012", "period"),
])
def test_multiple_values_are_flagged_not_dropped(q, kind):
    assert f"multiple_{kind}" in ex(q)["notes"]


@pytest.mark.parametrize("q, value", [
    ("ventas entre 2010 y 2012", ["2010-01-01", "2013-01-01"]),
    ("ventas del 2010 al 2012", ["2010-01-01", "2013-01-01"]),
    ("ventas entre enero y marzo de 2012", ["2012-01-01", "2012-04-01"]),
    ("ventas de enero a marzo de 2012", ["2012-01-01", "2012-04-01"]),
])
def test_explicit_ranges(q, value):
    assert ex(q)["period"]["value"] == value


def test_limit_before_noun():
    assert ex("las 10 canciones más vendidas de Santana")["limit"] == 10
