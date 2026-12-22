"""Structured output of the board report narrative. Numbers travel as metric ids, never digits."""

from pydantic import BaseModel, Field

from agents.forecast.schemas import CommentaryPoint


class RiskPoint(CommentaryPoint):
    risk_id: str | None = Field(
        default=None,
        description="Id of the documented risk this point is about (R1, R2, ...), so code can "
        "cite its page; empty for a caveat of the plan",
    )


class ReportNarrative(BaseModel):
    headline: str = Field(
        description="One sentence; numbers as metric ids in braces, e.g. 'needs {M4}'"
    )
    summary: list[CommentaryPoint]
    funding: list[CommentaryPoint]
    risks: list[RiskPoint]
