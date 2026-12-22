"""The model as an Excel workbook with live formulas, built from the approved plan."""

from agents.workbook.build import WorkbookError, build
from agents.workbook.source import ModelSource, cases_from_scenarios

__all__ = ["ModelSource", "WorkbookError", "build", "cases_from_scenarios"]
