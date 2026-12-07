"""Etapa 5: API HTTP. Un endpoint de consulta, el catálogo y la salud."""
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException
from starlette.responses import JSONResponse

from app import db, engine, schemas
from app.intents import INTENTS

MAX_BODY = 16 * 1024


@asynccontextmanager
async def lifespan(app):
    app.state.catalogs = db.load_catalogs()  # FileNotFoundError si falta la BD: falla al arrancar
    yield


app = FastAPI(title="nl-to-safe-sql", lifespan=lifespan)


class BodyLimit:
    """ASGI puro: lee el cuerpo completo con tope de 16 KB ANTES de llamar a la app."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        length = dict(scope["headers"]).get(b"content-length")
        if length is not None and not length.isdigit():
            return await self._reject(400, "Content-Length inválido.", scope, receive, send)
        if length is not None and int(length) > MAX_BODY:
            return await self._reject(413, "Cuerpo demasiado grande.", scope, receive, send)
        body = b""
        while True:  # también cubre cuerpos sin Content-Length (chunked)
            msg = await receive()
            if msg["type"] == "http.disconnect":
                return
            body += msg.get("body", b"")
            if len(body) > MAX_BODY:
                return await self._reject(413, "Cuerpo demasiado grande.", scope, receive, send)
            if not msg.get("more_body"):
                break
        replayed = False

        async def replay():
            nonlocal replayed
            if replayed:
                return await receive()  # después del cuerpo solo queda esperar desconexión
            replayed = True
            return {"type": "http.request", "body": body, "more_body": False}

        await self.app(scope, replay, send)

    async def _reject(self, status, detail, scope, receive, send):
        await JSONResponse({"detail": detail}, status_code=status)(scope, receive, send)


app.add_middleware(BodyLimit)


@app.post("/ask", response_model=schemas.AskResponse)
def ask(req: schemas.AskRequest):
    ctx = req.context.model_dump(exclude_none=True) if req.context else None
    try:
        res = engine.ask(req.question, ctx, app.state.catalogs)
    except engine.InvalidContext as e:
        raise HTTPException(422, str(e)) from e
    if req.execute and res["state"] == "ready" and res["intent"]["level"] == "llm":
        # la intención la eligió el LLM: se devuelve el SQL para revisarlo, pero no se ejecuta
        res["notes"].append("llm_not_executed")
    elif req.execute and res["state"] == "ready":
        try:
            res["rows"] = db.run(res["sql"], res["sql_params"])
        except db.QueryTimeout as e:
            raise HTTPException(504, "La consulta excedió el tiempo máximo.") from e
    return res


@app.get("/intents")
def list_intents():
    return {
        n: {"examples": i["examples"], "required": sorted(i["required"]),
            "optional": sorted(i["optional"]), "sql": i["sql"]}
        for n, i in INTENTS.items()
    }


@app.get("/health")
def health():
    return {"status": "ok", "intents": len(INTENTS)}
