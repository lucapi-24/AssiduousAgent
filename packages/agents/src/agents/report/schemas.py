"""Structured output of the board report narrative. Numbers travel as metric ids, never digits."""

from pydantic import BaseModel, Field

from agents.forecast.schemas import CommentaryPoint


class ReportNarrative(BaseModel):
    headline: str = Field(
        description="One sentence; numbers as metric ids in braces, e.g. 'needs {M4}'"
    )
    summary: list[CommentaryPoint]
    funding: list[CommentaryPoint]
    risks: list[CommentaryPoint]
