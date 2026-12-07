import asyncio

import pytest
from fastapi.testclient import TestClient

from app import db, main

if not db.Path(db.DB_PATH).is_file():
    pytest.skip(
        "data/chinook.db no existe: ejecuta scripts/download_chinook.py", allow_module_level=True
    )


@pytest.fixture(scope="module")
def c():
    with TestClient(main.app) as client:
        yield client


def test_flow_missing_then_ready(c):
    r = c.post("/ask", json={"question": "facturas del cliente"})
    assert r.status_code == 200
    j = r.json()
    assert j["state"] == "missing_params" and j["sql"] is None and j["rows"] is None
    r = c.post("/ask", json={"question": "Luís Gonçalves", "context": j["context"],
                             "execute": True})
    j = r.json()
    assert r.status_code == 200 and j["state"] == "ready"
    assert j["rows"] and set(j["rows"][0]) == {"InvoiceId", "InvoiceDate", "Total"}
    assert len(j["rows"][0]["InvoiceDate"]) == 10
    assert j["sql_params"] == {"customer": 1, "start": None, "end": None, "limit": 100}


def test_execute_defaults_false(c):
    j = c.post("/ask", json={"question": "facturas de Luís Gonçalves"}).json()
    assert j["state"] == "ready" and j["rows"] is None


def test_execute_not_ready(c):
    j = c.post("/ask", json={"question": "facturas del cliente", "execute": True}).json()
    assert j["state"] != "ready" and j["rows"] is None and j["sql"] is None


CTX = {"intent": "customer_invoices", "params": {}}


@pytest.mark.parametrize("body", [
    {},
    {"question": ""},
    {"question": "   "},
    {"question": "a" * 301},
    {"question": "hola", "extra": 1},
    {"question": "hola", "context": {"intent": "nope", "params": {}}},
    {"question": "hola", "context": {"intent": "customer_invoices", "params": {"limit": 1000}}},
])
def test_invalid_input_422(c, body):
    assert c.post("/ask", json=body).status_code == 422


def test_forged_context_422(c):
    ctx = {"intent": "customer_invoices", "params": {"customer": 99999}}
    r = c.post("/ask", json={"question": "hola", "context": ctx})
    assert r.status_code == 422 and "cliente" in r.json()["detail"]


def test_context_param_not_accepted_422(c):
    ctx = {"intent": "customer_invoices", "params": {"artist": 1}}
    r = c.post("/ask", json={"question": "hola", "context": ctx})
    assert r.status_code == 422 and "no admite" in r.json()["detail"]


def test_timeout_504(c, monkeypatch):
    def boom(*a, **k):
        raise db.QueryTimeout("x")
    monkeypatch.setattr(main.db, "run", boom)
    r = c.post("/ask", json={"question": "facturas de Luís Gonçalves", "execute": True})
    assert r.status_code == 504


def test_body_too_big_413(c):
    r = c.post("/ask", json={"question": "a" * 20_000})
    assert r.status_code == 413


def test_chunked_body_413(c):
    def gen():
        yield b'{"question": "'
        for _ in range(20):
            yield b"a" * 1024
        yield b'"}'
    r = c.post("/ask", content=gen(), headers={"content-type": "application/json"})
    assert r.status_code == 413


def test_bad_content_length_400():
    sent = []

    async def app(scope, receive, send):
        raise AssertionError("no debe llegar")

    async def send(m):
        sent.append(m)

    scope = {"type": "http", "headers": [(b"content-length", b"abc")]}
    asyncio.run(main.BodyLimit(app)(scope, None, send))
    assert sent[0]["status"] == 400


def test_intents_and_health(c):
    j = c.get("/intents").json()
    assert len(j) == 8 and all(v["examples"] and "sql" in v for v in j.values())
    assert c.get("/health").json()["status"] == "ok"


def test_injection_over_http(c):
    r = c.post("/ask", json={"question": "'; DROP TABLE Invoice; --", "execute": True})
    j = r.json()
    assert r.status_code == 200 and j["state"] != "ready" and j["sql"] is None
    assert db.run("SELECT COUNT(*) AS n FROM Invoice", [])[0]["n"] == 412


def test_response_context_has_only_set_params():
    with TestClient(main.app) as c:
        r = c.post("/ask", json={"question": "facturas de Luís Gonçalves"}).json()
    assert r["context"] == {"intent": "customer_invoices", "params": {"customer": 1}}
