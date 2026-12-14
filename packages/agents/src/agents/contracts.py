"""Minimal, framework-agnostic contracts for pipeline stages.

These types deliberately say nothing about *how* an agent works (which LLM, which tools,
single or multi-agent). They only fix what the rest of the system relies on:
the ordered stages, what a stage receives, and what it must return.
"""

from enum import StrEnum
from typing import Any, Protocol
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class StageName(StrEnum):
    INGESTION = "ingestion"
    # Historicals come before assumptions (the brief lists them the other way round): drivers
    # are computed from the integrated statements, and an override of a historical line must
    # mark the drivers stale. See ADR 0003.
    HISTORICALS = "historicals"
    ASSUMPTIONS = "assumptions"
    FORECAST = "forecast"
    SCENARIOS = "scenarios"
    REPORT = "report"


# Fixed order required by the brief. A human approves each stage before the next one runs.
PIPELINE: tuple[StageName, ...] = tuple(StageName)


class Citation(BaseModel):
    """Where a number or statement came from. Every assumption must carry at least one."""

    model_config = ConfigDict(frozen=True)

    document_id: UUID
    page: int | None = Field(default=None, ge=1)
    quote: str = Field(min_length=1, max_length=2000)


class StageContext(BaseModel):
    """Input given to a stage: which run it belongs to and the approved outputs so far."""

    model_config = ConfigDict(frozen=True)

    plan_run_id: UUID
    company_id: UUID
    approved_outputs: dict[StageName, dict[str, Any]] = Field(default_factory=dict)


class StageOutput(BaseModel):
    """Result of a stage, stored for human review before the pipeline advances."""

    model_config = ConfigDict(frozen=True)

    stage: StageName
    payload: dict[str, Any]
    citations: list[Citation] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class Agent(Protocol):
    """Anything that can execute one pipeline stage."""

    stage: StageName

    async def run(self, ctx: StageContext) -> StageOutput: ...
