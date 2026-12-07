"""Etapa 4: estados y contexto sin estado. Une entidades + intención y decide si hay SQL."""
from app import entities, intents, llm_fallback
from app.intents import INTENTS

PARAM_ES = {
    "customer": "cliente", "artist": "artista", "genre": "género", "country": "país",
    "invoice_id": "factura", "year": "año", "period": "periodo", "limit": "límite",
}
PERIOD_MSG = "Indica un periodo explícito, por ejemplo 'en 2012' o 'enero de 2012'."


class InvalidContext(ValueError):
    pass


def _check_context(context: dict, catalogs: dict) -> dict:
    """Verifica pertenencia a los catálogos; devuelve {param: valor plano}."""
    name, params = context["intent"], dict(context.get("params") or {})
    if name not in INTENTS:
        raise InvalidContext(f"Intención desconocida: {name}")
    ids = {"customer": catalogs["customers"], "artist": catalogs["artists"],
           "genre": catalogs["genres"]}
    for k, v in params.items():
        if k not in intents.accepted(name):
            raise InvalidContext(f"El contexto trae '{k}', que '{name}' no admite.")
        if k in ids and v not in {i for i, _ in ids[k]}:
            raise InvalidContext(f"El contexto trae un {PARAM_ES[k]} que no existe.")
        if k == "country" and v not in catalogs["countries"]:
            raise InvalidContext("El contexto trae un país que no existe.")
    return params


def _label(k, v, catalogs):
    cat = {"customer": "customers", "artist": "artists", "genre": "genres"}.get(k)
    if cat:
        return dict(catalogs[cat])[v]
    return " a ".join(v) if k == "period" else str(v)


def _item(v):
    """Entidad de entities.extract -> {"value","label","match"}."""
    if isinstance(v, dict):
        return {"match": 1.0, **v}
    return {"value": v, "label": str(v), "match": 1.0}


def _reply(state, **kw):
    base = {"state": state, "intent": None, "params": {}, "missing": [], "candidates": None,
            "message": None, "sql": None, "sql_params": None, "rows": None, "context": None,
            "notes": [], "examples": None}
    return {**base, **kw}


def ask(question: str, context: dict | None, catalogs: dict) -> dict:
    ctx_params = _check_context(context, catalogs) if context else {}
    ents = entities.extract(question, catalogs)
    notes = ents.pop("notes")
    det = intents.detect(question, {**ents, "notes": notes})  # invoice_hash: prioridad absoluta

    if det and "tie" in det:
        return _reply("ambiguous", candidates={"intent": det["tie"]}, notes=notes,
                      message="Tu pregunta encaja con varias consultas. ¿Cuál quieres?")
    if det:
        name, intent = det["name"], {k: det[k] for k in ("name", "level", "confidence")}
        if context and context["intent"] != name:
            ctx_params = {}  # intención nueva: no se arrastran parámetros anteriores
    elif not context and (pick := llm_fallback.choose(question)):
        name = pick  # el LLM solo elige la intención; params y SQL siguen siendo del motor
        intent = {"name": name, "level": "llm", "confidence": 0.6}
    elif context:
        name = context["intent"]
        intent = {"name": name, "level": "context", "confidence": 1.0}
    else:
        return _reply("no_intent", notes=notes, examples={n: i["examples"][:2]
                      for n, i in INTENTS.items()},
                      message="No entendí la pregunta. Prueba con alguno de estos ejemplos.")

    ok = intents.accepted(name)
    found = dict(ents)
    # una fecha sin resolver cuenta como filtro de periodo que la pregunta pidió
    if {"period_needs_year", "relative_date"} & set(notes):
        found["period"] = None

    # params resueltos: contexto primero, la pregunta nueva pisa
    params = {k: {"value": v, "label": _label(k, v, catalogs), "match": 1.0}
              for k, v in ctx_params.items()}
    cands = {}
    if "period" in found and "year" not in found:
        params.pop("year", None)  # un rango de varios años no es "un año"
    for k, v in found.items():
        if v is None:
            params.pop("period", None)
        elif isinstance(v, dict) and "candidates" in v:
            cands[k] = v["candidates"]
            params.pop(k, None)
        else:
            params[k] = _item(v)

    def reply(state, **kw):
        plain = {k: p["value"] for k, p in params.items()}
        return _reply(state, intent=intent, params=params, notes=notes,
                      context={"intent": name, "params": plain}, **kw)

    multi = [n.removeprefix("multiple_") for n in notes if n.startswith("multiple_")]
    if multi:
        return reply("unsupported", message="Indica un solo valor de "
                     + ", ".join(PARAM_ES.get(m, m) for m in multi) + " por pregunta.")
    bad = [k for k in found if k not in ok]
    if bad:
        return reply("unsupported", message=f"No puedo filtrar '{name}' por "
                     + ", ".join(PARAM_ES[k] for k in bad) + ".")
    if cands:
        return reply("ambiguous", candidates=cands,
                     message="Hay varias coincidencias para "
                     + ", ".join(PARAM_ES[k] for k in cands) + ". Escribe el nombre completo.")
    missing = [k for k in sorted(INTENTS[name]["required"]) if k not in params]
    msgs = [INTENTS[name]["missing_message"][k] for k in missing]
    if {"period_needs_year", "relative_date"} & set(notes):
        missing.append("period")
        msgs.append(PERIOD_MSG)
    if missing:
        return reply("missing_params", missing=missing, message=" ".join(msgs))
    plain = {k: p["value"] for k, p in params.items()}
    return reply("ready", sql=INTENTS[name]["sql"], sql_params=intents.bind(name, plain))
