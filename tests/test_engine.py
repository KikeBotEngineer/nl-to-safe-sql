import pytest
from pydantic import ValidationError

from app import db, engine, intents
from app.schemas import AskRequest, Context

if not db.Path(db.DB_PATH).is_file():
    pytest.skip(
        "data/chinook.db no existe: ejecuta scripts/download_chinook.py", allow_module_level=True
    )

CATALOGS = db.load_catalogs()


def ask(q, ctx=None):
    return engine.ask(q, ctx, CATALOGS)


def test_missing_then_ready():
    r = ask("facturas del cliente")  # ejemplo literal de §7
    assert r["state"] == "missing_params" and r["missing"] == ["customer"] and r["sql"] is None
    assert r["context"] == {"intent": "customer_invoices", "params": {}}
    r = ask("Luís Gonçalves", r["context"])
    assert r["state"] == "ready" and r["sql_params"]["customer"] == 1
    assert r["params"]["customer"]["label"] == "Luís Gonçalves"
    assert r["context"]["params"] == {"customer": 1}


def test_ambiguous_then_ready():
    r = ask("facturas de Frank")
    assert r["state"] == "ambiguous" and r["sql"] is None and len(r["candidates"]["customer"]) > 1
    full = r["candidates"]["customer"][0]["label"]
    r = ask(full, r["context"])
    assert r["state"] == "ready" and r["sql"]


def test_unsupported():
    r = ask("ventas por país de rock")
    assert r["state"] == "unsupported" and r["sql"] is None and "género" in r["message"]
    r = ask("ventas por género en Alemania y Brasil")
    assert r["state"] == "unsupported" and r["sql"] is None


@pytest.mark.parametrize("q", ["ventas por país en enero", "ventas por país el mes pasado"])
def test_missing_period(q):
    r = ask(q)
    assert r["state"] == "missing_params" and r["missing"] == ["period"] and r["sql"] is None


def test_no_intent():
    r = ask("¿qué hora es?")
    assert r["state"] == "no_intent" and r["context"] is None and r["sql"] is None
    assert set(r["examples"]) == set(intents.INTENTS)
    assert all(len(v) == 2 for v in r["examples"].values())


def test_tie():
    r = ask("ventas por país y por género")
    assert r["state"] == "ambiguous" and r["sql"] is None
    assert set(r["candidates"]["intent"]) == {"sales_by_country", "sales_by_genre"}


def test_context_replacement():
    r = ask("álbumes de Led Zeppelin", {"intent": "customer_invoices", "params": {"customer": 1}})
    assert r["state"] == "ready" and r["intent"]["name"] == "artist_albums"
    assert "customer" not in r["sql_params"] and "customer" not in r["context"]["params"]


def test_followup_refinement():
    r = ask("top 5 canciones")
    assert r["state"] == "ready"
    r = ask("en 2011", r["context"])
    assert r["state"] == "ready" and r["intent"]["level"] == "context"
    assert r["sql_params"]["start"] == "2011-01-01" and r["sql_params"]["limit"] == 5


def test_limit_cap():
    r = ask("top 500 canciones")
    assert r["state"] == "ready" and r["sql_params"]["limit"] == 100
    assert "limit_capped" in r["notes"]


def test_security_followup():
    r = ask("'; DROP TABLE Invoice; --", {"intent": "customer_invoices", "params": {}})
    assert r["state"] != "ready" and r["sql"] is None


@pytest.mark.parametrize("ctx", [
    {"intent": "customer_invoices", "params": {"customer": 99999}},
    {"intent": "top_tracks", "params": {"artist": 99999}},
    {"intent": "sales_by_genre", "params": {"country": "Atlantis"}},
    {"intent": "artist_albums", "params": {"customer": 1}},
])
def test_forged_context(ctx):
    with pytest.raises(engine.InvalidContext):
        ask("facturas", ctx)


@pytest.mark.parametrize("ctx", [
    {"intent": "drop_table"},
    {"intent": "top_tracks", "extra": 1},
    {"intent": "top_tracks", "params": {"sql": "x"}},
    {"intent": "top_tracks", "params": {"limit": 1000}},
    {"intent": "top_tracks", "params": {"period": ["2012-02-01", "2012-01-01"]}},
    {"intent": "top_tracks", "params": {"period": ["2012-02-30", "2012-03-01"]}},
    {"intent": "top_tracks", "params": {"period": ["2012-01-01"]}},
    {"intent": "top_tracks", "params": {"customer": {"a": [1]}}},
])
def test_schema_rejects(ctx):
    with pytest.raises(ValidationError):
        Context(**ctx)


@pytest.mark.parametrize("q", ["   ", "", "a" * 301])
def test_request_rejects(q):
    with pytest.raises(ValidationError):
        AskRequest(question=q)


def test_context_roundtrip():
    c = Context(intent="top_tracks", params={"period": ["2012-01-01", "2013-01-01"], "limit": 5})
    assert c.model_dump(exclude_none=True)["params"]["limit"] == 5
    assert ask("canciones", c.model_dump(exclude_none=True))["state"] == "ready"


QUESTIONS = [
    "facturas del cliente", "facturas de Frank", "facturas de Luís Gonçalves en 2011",
    "detalle de la factura 98", "detalle de la #98", "álbumes de Led Zeppelin", "álbumes",
    "top 5 canciones más vendidas en 2012", "top 10 canciones de rock", "ventas por país de rock",
    "ventas por país en enero", "ventas por país el mes pasado", "ventas por país en 2011",
    "ventas por género en Alemania", "ventas en Alemania y Brasil", "ingresos por mes",
    "ingresos por mes de 2010", "ventas por agente de soporte", "¿qué hora es?",
    "'; DROP TABLE Invoice; --", "facturas de '; DROP TABLE Invoice; --",
    "factura 1 OR 1=1", "ventas por país y por género", "", "x" * 300,
]


@pytest.mark.parametrize("q", QUESTIONS)
def test_invariant(q):
    r = ask(q)
    assert (r["sql"] is None) == (r["state"] != "ready")
    if r["state"] != "ready":
        assert r["sql_params"] is None


def test_huge_invoice_number_is_not_an_invoice_id():
    r = ask("detalle de la factura 99999999999999999999")
    assert r["state"] == "missing_params" and r["sql"] is None


def test_hash_id_has_absolute_priority_without_vocabulary():
    r = ask("muéstrame #412")
    assert r["state"] == "ready" and r["intent"]["level"] == "absolute"
    assert r["sql_params"]["invoice_id"] == 412
