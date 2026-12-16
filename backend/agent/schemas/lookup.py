"""Public, per-turn retrieval diagnostics. No query arguments, rows or errors."""

from typing import Literal

from pydantic import BaseModel, Field


class Lookup(BaseModel):
    tool: str
    source: Literal["TimescaleDB", "Neo4j", "Qdrant", "Unknown"]
    outcome: Literal["data", "empty", "failed"]
    duration_ms: int = Field(ge=0)


class LookupRound(BaseModel):
    duration_ms: int = Field(ge=0)
    calls: list[Lookup]
