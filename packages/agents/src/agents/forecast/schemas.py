"""Structured output of the forecast commentary. Numbers travel as metric ids, never digits."""

from pydantic import BaseModel, Field


class CommentaryPoint(BaseModel):
    text: str = Field(
        description="One or two sentences. Write every number as its metric id in braces, "
        "e.g. 'Revenue reaches {M12} in FY2031'. Fiscal years (FY2027) and months (Jan 2027) "
        "may be written out; no other digits"
    )


class Commentary(BaseModel):
    points: list[CommentaryPoint]
