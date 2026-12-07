import pytest

from app import db, engine, llm_fallback
from app.intents import INTENTS

Q = "algo de rock que guste mucho"  # sin vocabulario: las reglas no la detectan


@pytest.fixture
def on(monkeypatch):
    monkeypatch.setenv("LLM_FALLBACK", "on")
    monkeypatch.setenv("GEMINI_API_KEY", "fake")


def mock(monkeypatch, out):
    seen = []

    def fake(prompt):
        seen.append(prompt)
        if isinstance(out, Exception):
            raise out
        return out

    monkeypatch.setattr(llm_fallback, "_call_model", fake)
    return seen


@pytest.mark.parametrize("out", [
    "DROP TABLE", "top_tracks; DELETE", "TOP_TRACKS ", "Top_Tracks", "", "none", None, 42,
    RuntimeError("x"), TimeoutError(),
])
def test_invalid_output_is_none(on, monkeypatch, out):
    mock(monkeypatch, out)
    assert llm_fallback.choose(Q) is None


def test_exact_name_after_strip(on, monkeypatch):
    mock(monkeypatch, " top_tracks\n")
    assert llm_fallback.choose(Q) == "top_tracks"


def test_prompt_has_question_and_intents_only(on, monkeypatch):
    seen = mock(monkeypatch, "none")
    llm_fallback.choose(Q)
    p = seen[0] + llm_fallback.SYSTEM
    assert Q in p and all(n in p for n in INTENTS)
    for bad in ("SELECT", "FROM", "JOIN", "Invoice", "InvoiceLine", "Track ", "Customer"):
        assert bad not in p
    assert "no confiable" in llm_fallback.SYSTEM and "none" in llm_fallback.SYSTEM


def test_disabled_without_flag_or_key(monkeypatch):
    def boom(prompt):
        raise AssertionError("no debe llamarse")

    monkeypatch.setattr(llm_fallback, "_call_model", boom)
    monkeypatch.delenv("LLM_FALLBACK", raising=False)
    monkeypatch.setenv("GEMINI_API_KEY", "fake")
    assert llm_fallback.choose(Q) is None
    monkeypatch.setenv("LLM_FALLBACK", "on")
    monkeypatch.delenv("GEMINI_API_KEY")
    assert llm_fallback.choose(Q) is None


def test_missing_package_is_none(on, monkeypatch):
    monkeypatch.setitem(__import__("sys").modules, "google", None)
    monkeypatch.setitem(__import__("sys").modules, "google.genai", None)
    assert llm_fallback.choose(Q) is None


def test_real_request_config():
    pytest.importorskip("google.genai")
    from google.genai import types

    cfg = types.GenerateContentConfig(
        system_instruction=llm_fallback.SYSTEM, temperature=0, max_output_tokens=16,
        response_mime_type="text/x.enum",
        response_schema=types.Schema(type=types.Type.STRING, enum=[*INTENTS, "none"]),
        http_options=types.HttpOptions(timeout=llm_fallback.TIMEOUT_MS),
    )
    assert cfg.response_schema.enum[-1] == "none"
    # _call_model construye lo mismo: una clave falsa debe fallar en red, no por mal uso de la API
    from unittest import mock as m
    with m.patch("google.genai.Client") as client:
        client.return_value.models.generate_content.return_value.text = "top_tracks"
        import os
        with m.patch.dict(os.environ, {"GEMINI_API_KEY": "fake"}):
            assert llm_fallback._call_model("p") == "top_tracks"
        kw = client.return_value.models.generate_content.call_args.kwargs
        assert kw["config"].temperature == 0 and kw["config"].response_mime_type == "text/x.enum"


# --- motor ---
needs_db = pytest.mark.skipif(not db.Path(db.DB_PATH).is_file(), reason="data/chinook.db no existe")


@pytest.fixture
def ask():
    cats = db.load_catalogs()
    return lambda q, ctx=None: engine.ask(q, ctx, cats)


@needs_db
def test_off_by_default_never_calls(monkeypatch, ask):
    monkeypatch.delenv("LLM_FALLBACK", raising=False)

    def boom(prompt):
        raise AssertionError("no debe llamarse")

    monkeypatch.setattr(llm_fallback, "_call_model", boom)
    assert ask("cuéntame un chiste")["state"] == "no_intent"
    assert ask(Q)["state"] == "no_intent"


@needs_db
def test_llm_picks_intent_params_from_entities(on, monkeypatch, ask):
    mock(monkeypatch, "top_tracks")
    r = ask(Q)
    assert r["intent"] == {"name": "top_tracks", "level": "llm", "confidence": 0.6}
    assert r["params"]["genre"]["label"] == "Rock"
    assert r["state"] == "ready" and r["sql"] == INTENTS["top_tracks"]["sql"]


@needs_db
def test_context_and_tie_never_call_llm(on, monkeypatch, ask):
    def boom(prompt):
        raise AssertionError("no debe llamarse")

    monkeypatch.setattr(llm_fallback, "_call_model", boom)
    r = ask("facturas del cliente")
    r = ask("Luís Gonçalves", r["context"])
    assert r["intent"]["level"] == "context"
    assert ask("ventas por país y por mes")["state"] == "ambiguous"


@needs_db
def test_llm_level_is_never_executed(on, monkeypatch):
    from fastapi.testclient import TestClient

    from app import main

    mock(monkeypatch, "top_tracks")

    def boom(*a, **k):
        raise AssertionError("no debe ejecutarse SQL elegido por el LLM")

    monkeypatch.setattr(main.db, "run", boom)
    with TestClient(main.app) as c:
        r = c.post("/ask", json={"question": Q, "execute": True}).json()
    assert r["state"] == "ready" and r["intent"]["level"] == "llm"
    assert r["rows"] is None and "llm_not_executed" in r["notes"]
    assert r["sql"] == INTENTS["top_tracks"]["sql"]
