"""Structured output of the driver review call. Values travel as strings, parsed in code."""

from pydantic import BaseModel, Field

from fin_engine import DriverKey


class DriverProposal(BaseModel):
    driver: DriverKey
    value: str = Field(
        description="New value in the unit shown in the driver table: percent for ratios "
        "('25' means 25%), days, a currency amount or a count. Digits, '.' and '-' only"
    )
    rationale: str = Field(description="One or two sentences: why the evidence supports it")
    fact_ids: list[str] = Field(description="Ids of the evidence facts that support it, e.g. F3")


class RiskNote(BaseModel):
    text: str = Field(description="One sentence on a risk to the plan")
    fact_ids: list[str] = Field(description="Ids of the evidence facts behind it")


class DriverReview(BaseModel):
    proposals: list[DriverProposal]
    risks: list[RiskNote]
