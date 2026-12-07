"""Etapa 4: modelos Pydantic. Frontera de confianza: todo lo que llega del cliente pasa por aquí."""
import re
from datetime import date
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.intents import INTENTS

IntentName = Literal[tuple(INTENTS)]
Id = Annotated[int, Field(ge=1)]
_ISO = re.compile(r"\d{4}-\d{2}-\d{2}")


class ContextParams(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)  # sin coerción: "1" o true -> 422
    customer: Id | None = None
    artist: Id | None = None
    genre: Id | None = None
    country: str | None = Field(None, min_length=1, max_length=60)
    invoice_id: int | None = Field(None, ge=1, le=1_000_000_000)
    year: int | None = Field(None, ge=1900, le=2099)
    period: list[str] | None = Field(None, min_length=2, max_length=2)
    limit: int | None = Field(None, ge=1, le=100)

    @field_validator("period")
    @classmethod
    def _period(cls, v):
        if v is None:
            return v
        if not all(_ISO.fullmatch(s) for s in v):
            raise ValueError("las fechas deben ser YYYY-MM-DD")
        start, end = (date.fromisoformat(s) for s in v)  # ValueError si no existe la fecha
        if not start < end:
            raise ValueError("el inicio del periodo debe ser anterior al fin")
        return v


class Context(BaseModel):
    model_config = ConfigDict(extra="forbid")
    intent: IntentName
    params: ContextParams = Field(default_factory=ContextParams)


class AskRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    question: str = Field(min_length=1, max_length=300)
    context: Context | None = None
    execute: bool = False


class AskResponse(BaseModel):
    state: Literal["ready", "missing_params", "ambiguous", "unsupported", "no_intent"]
    intent: dict[str, Any] | None = None
    params: dict[str, Any] = {}
    missing: list[str] = []
    candidates: dict[str, list[Any]] | None = None
    message: str | None = None
    sql: str | None = None
    sql_params: dict[str, Any] | None = None
    rows: list[dict[str, Any]] | None = None
    context: dict[str, Any] | None = None  # tal cual lo arma el motor: sin nulos
    notes: list[str] = []
    examples: dict[str, list[str]] | None = None
