"""Report stage: a board deck of fewer than five slides from the approved plan."""

from agents.report.config import ReportConfig
from agents.report.content import ApprovedPlan, PlanError
from agents.report.render import render
from agents.report.spec import Deck
from agents.report.stage import (
    ReportResult,
    build,
    edit,
    narrative_from_payload,
    payload,
    run_stage,
    stage_output,
)

__all__ = [
    "ApprovedPlan",
    "Deck",
    "PlanError",
    "ReportConfig",
    "ReportResult",
    "build",
    "edit",
    "narrative_from_payload",
    "payload",
    "render",
    "run_stage",
    "stage_output",
]
