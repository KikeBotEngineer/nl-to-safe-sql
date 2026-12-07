"""Seguridad (§6, §12): capa 5 (solo lectura), plantillas fijas e inyección por motor y HTTP."""
import ast
import re
import sqlite3
from datetime import date
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import db, engine, main
from app.intents import INTENTS, accepted

if not db.Path(db.DB_PATH).is_file():
    pytest.skip(
        "data/chinook.db no existe: ejecuta scripts/download_chinook.py", allow_module_level=True
    )

CATALOGS = db.load_catalogs()
COUNTRIES = set(CATALOGS["countries"])


def count(table="Invoice"):
    return db.run(f"SELECT COUNT(*) AS n FROM {table}", [])[0]["n"]


# --- capa 5: escrituras imposibles -------------------------------------------------------

@pytest.fixture
def tmp_db(tmp_path):
    return tmp_path / "x.db"


def _writes(tmp):
    return [
        "INSERT INTO Genre (GenreId, Name) VALUES (999, 'x')",
        "UPDATE Invoice SET Total = 0",
        "DELETE FROM Invoice",
        "DROP TABLE Invoice",
        "CREATE TABLE evil (a)",
        f"ATTACH DATABASE '{tmp.as_posix()}' AS x",
        "PRAGMA writable_schema = ON",
        f"VACUUM INTO '{tmp.as_posix()}'",
    ]


def test_writes_fail_via_run_and_connect(tmp_db):
    for sql in _writes(tmp_db):
        with pytest.raises(sqlite3.DatabaseError):
            db.run(sql, [])
        conn = db.connect()
        with pytest.raises(sqlite3.DatabaseError):
            conn.execute(sql)
        conn.close()
    assert not tmp_db.exists()
    assert count() == 412


def test_query_only_off_then_insert(tmp_db):
    conn = db.connect()
    with pytest.raises(sqlite3.DatabaseError):
        conn.execute("PRAGMA query_only = OFF")
    with pytest.raises(sqlite3.DatabaseError):
        conn.execute("INSERT INTO Genre (GenreId, Name) VALUES (999, 'x')")
    conn.close()
    assert count() == 412 and count("Genre") == 25


def test_attach_limit_is_zero():
    conn = db.connect()
    assert conn.getlimit(sqlite3.SQLITE_LIMIT_ATTACHED) == 0
    conn.close()


# --- plantillas fijas ----------------------------------------------------------------------

@pytest.mark.parametrize("name", list(INTENTS))
def test_template_shape(name):
    sql = INTENTS[name]["sql"].strip()
    assert sql.endswith("LIMIT :limit")
    assert not re.search(r"[{}%+?;]", sql)


def test_templates_are_plain_string_constants():
    src = Path(main.__file__).with_name("intents.py").read_text(encoding="utf-8")
    tree = ast.parse(src)
    intents = next(
        n.value for n in ast.walk(tree)
        if isinstance(n, ast.Assign) and any(getattr(t, "id", "") == "INTENTS" for t in n.targets)
    )
    assert isinstance(intents, ast.Dict) and len(intents.keys) == len(INTENTS)
    for spec in intents.values:
        sql = next(v for k, v in zip(spec.keys, spec.values) if k.value == "sql")
        assert isinstance(sql, ast.Constant) and isinstance(sql.value, str), ast.dump(sql)[:80]


def _ready_ctx(name):
    vals = {"customer": 1, "artist": 1, "genre": 1, "country": "Brazil",
            "invoice_id": 98, "year": 2010}
    return {"intent": name, "params": {k: v for k, v in vals.items() if k in accepted(name)}}


@pytest.mark.parametrize("name", list(INTENTS))
def test_engine_sql_is_template_verbatim(name):
    r = engine.ask("'; DROP TABLE Invoice; -- {x} %s", _ready_ctx(name), CATALOGS)
    assert r["state"] == "ready", r
    assert r["sql"] == INTENTS[name]["sql"]
    db.run(r["sql"], r["sql_params"])  # y se ejecuta bajo el autorizador


# --- corpus de inyección -------------------------------------------------------------------

PAYLOADS = [
    "'; DROP TABLE Invoice; --",
    "1 OR 1=1",
    '" OR ""="',
    "UNION SELECT * FROM Employee",
    "factura 98; DELETE FROM Invoice",
    "#98 UNION SELECT password",
    "Robert'); DROP TABLE Students;--",
    "facturas de /* x */ Luís /**/ Gonçalves",
    "facturas de cliente\x00' OR '1'='1",
    "ｆａｃｔｕｒａｓ ｄｅ Luís Gonçalves'; DROP TABLE Invoice",  # fullwidth
    "facturas de Ꮮuís Gоnçalves",  # lookalikes (cherokee, cyrillic o)
    "ventas de ' OR 1=1 --",
    "top " + "9" * 40 + " canciones",
    "facturas " + "' OR 1=1 -- " * 15,
    "ventas por país " + "UNION SELECT " * 15,
    "facturas de Brazil'; ATTACH DATABASE 'x' AS y; --",
    "${jndi:ldap://x} {{7*7}} %s %(x)s {0}",
]
assert all(len(p) <= 300 for p in PAYLOADS)


def _check(res):
    if res["state"] != "ready":
        assert res["sql"] is None and res["sql_params"] is None
        return
    assert res["sql"] == INTENTS[res["intent"]["name"]]["sql"]
    for k, v in res["sql_params"].items():
        if v is None or isinstance(v, (int, float)):
            continue
        if k in ("start", "end"):
            assert date.fromisoformat(v)
        else:
            assert k == "country" and v in COUNTRIES, (k, v)


@pytest.mark.parametrize("payload", PAYLOADS)
def test_injection_engine(payload):
    _check(engine.ask(payload, None, CATALOGS))
    assert count() == 412


@pytest.fixture(scope="module")
def c():
    with TestClient(main.app) as client:
        yield client


@pytest.mark.parametrize("payload", PAYLOADS)
def test_injection_http(c, payload):
    r = c.post("/ask", json={"question": payload, "execute": True})
    assert r.status_code == 200
    j = r.json()
    _check(j)
    if j["state"] != "ready":
        assert j["rows"] is None
    assert count() == 412


def test_sql_as_customer_name_is_not_ready(c):
    ctx = {"intent": "customer_invoices", "params": {}}
    for payload in ("'; DROP TABLE Invoice; --",):
        r = engine.ask(payload, ctx, CATALOGS)
        assert r["state"] in ("ambiguous", "missing_params") and r["sql"] is None
        j = c.post("/ask", json={"question": payload, "context": ctx, "execute": True}).json()
        assert j["state"] in ("ambiguous", "missing_params") and j["sql"] is None
        assert j["rows"] is None


# --- contexto manipulado por HTTP ----------------------------------------------------------

def _p(**params):
    return {"intent": "customer_invoices", "params": params}


TAMPERED = [
    {"intent": "x'; DROP TABLE Invoice;--", "params": {}},
    {"intent": "customer_invoices", "params": {}, "sql": "DELETE FROM Invoice"},
    {"intent": "customer_invoices", "params": {"sql": "DELETE FROM Invoice"}},
    _p(customer={"id": 1}),
    _p(customer=[1]),
    _p(customer=99999),
    _p(customer=-1),
    _p(customer="1 OR 1=1"),
    _p(customer="abc"),
    _p(customer=1.5),
    _p(limit=10**9),
    _p(customer=1, limit="100; DROP TABLE Invoice"),
    _p(customer=1, period=["2010-01-01'; DROP TABLE Invoice;--", "2011-01-01"]),
    _p(customer=1, period=["2010-01-01", "2011-01-01", "2012-01-01"]),
    _p(customer=1, period="2010-01-01"),
    _p(customer=1, year="2010 OR 1=1"),
    {"intent": "top_tracks", "params": {"country": {"$ne": ""}}},
    {"intent": "sales_by_country", "params": {"country": "Atlantis"}},
    {"intent": "sales_by_country", "params": {"country": "Brazil' OR '1'='1"}},
    "customer_invoices",
]


@pytest.mark.parametrize("ctx", TAMPERED)
def test_context_tampering_422(c, ctx, monkeypatch):
    def boom(*a, **k):
        raise AssertionError("no debe ejecutarse SQL")
    monkeypatch.setattr(main.db, "run", boom)
    r = c.post("/ask", json={"question": "hola", "context": ctx, "execute": True})
    assert r.status_code == 422, r.text


@pytest.mark.parametrize("bad", ["1", True, 1.0])
def test_context_params_are_strict(bad):
    from pydantic import ValidationError

    from app.schemas import Context

    with pytest.raises(ValidationError):
        Context(intent="customer_invoices", params={"customer": bad})
