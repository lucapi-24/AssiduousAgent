"""Historicals stage: integrated 3-year statements and KPIs from the verified facts.

No LLM is involved. The engine builds the statements, runs the integrity checks and lists every
gap, plug and conflict for review. A person can override any line of any year; the stage is
then rebuilt with the override and the checks run again.
"""

import re
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Any

from agents.contracts import StageName, StageOutput
from agents.facts import (
    USABLE_NUMBERS,
    FactRecord,
    annual_year_ends,
    citations,
    source_index,
    to_figures,
)
from docproc.numbers import SCALE_FACTOR
from fin_engine import (
    LINE_SPECS,
    Historicals,
    Line,
    Override,
    Severity,
    YearKpis,
    build_historicals,
    compute_kpis,
    year_ends_back,
)

HISTORICAL_YEARS = 3
_ISO_CURRENCY = re.compile(r"[A-Z]{3}")


class NoAnnualFiguresError(ValueError):
    """No full-year income statement or cash flow was extracted."""


@dataclass(frozen=True, slots=True)
class HistoricalsResult:
    historicals: Historicals
    kpis: list[YearKpis]
    currency: str | None

    @property
    def latest_year(self) -> date:
        return self.historicals.years[-1].end


def statement_tolerance(records: Sequence[FactRecord]) -> Decimal:
    """Statements printed in thousands tie to within a thousand, not to the unit."""
    scales = [SCALE_FACTOR[r.fact.scale] for r in records if r.status in USABLE_NUMBERS]
    return max(scales, default=Decimal(1))


def _currency(records: Sequence[FactRecord]) -> str | None:
    units = Counter(r.fact.unit for r in records if _ISO_CURRENCY.fullmatch(r.fact.unit))
    return units.most_common(1)[0][0] if units else None


def build_stage(
    records: Sequence[FactRecord],
    *,
    years: int = HISTORICAL_YEARS,
    overrides: Mapping[tuple[Line, date], Override] | None = None,
) -> HistoricalsResult:
    ends = annual_year_ends(records)
    if not ends:
        msg = "No full-year income statement or cash flow statement was extracted"
        raise NoAnnualFiguresError(msg)
    historicals = build_historicals(
        to_figures(records),
        year_ends_back(ends[-1], years),
        overrides=overrides,
        tolerance=statement_tolerance(records),
    )
    return HistoricalsResult(historicals, compute_kpis(historicals), _currency(records))


# --- Serialisation for storage, the API and the UI -------------------------------------------


def payload(result: HistoricalsResult) -> dict[str, Any]:
    h = result.historicals
    return {
        "currency": result.currency,
        "line_order": [line.value for line in Line],
        "years": [
            {
                "label": year.label,
                "end": year.end.isoformat(),
                "complete": year.complete,
                "lines": [
                    {
                        "line": line.value,
                        "statement": LINE_SPECS[line].statement.value,
                        "amount": str(value.amount),
                        "origin": value.origin.value,
                        "sources": list(value.sources),
                        "note": value.note,
                    }
                    for line in Line
                    if (value := year.lines.get(line)) is not None
                ],
            }
            for year in h.years
        ],
        "checks": [
            {
                "name": c.name,
                "passed": c.passed,
                "difference": str(c.difference),
                "detail": c.detail,
            }
            for c in h.checks
        ],
        "issues": [
            {
                "severity": i.severity.value,
                "message": i.message,
                "period": i.period,
                "line": i.line.value if i.line else None,
            }
            for i in h.issues
        ],
        "kpis": {yk.label: {k.value: str(v) for k, v in yk.values.items()} for yk in result.kpis},
    }


def stage_output(result: HistoricalsResult, records: Sequence[FactRecord]) -> StageOutput:
    by_id = {str(r.id): r for r in records}
    sources = [s for y in result.historicals.years for v in y.lines.values() for s in v.sources]
    warnings = [
        f"{i.period}: {i.message}" if i.period else i.message
        for i in result.historicals.issues
        if i.severity is not Severity.INFO
    ]
    warnings += [f"Check failed: {c.detail}" for c in result.historicals.checks if not c.passed]
    return StageOutput(
        stage=StageName.HISTORICALS,
        payload={**payload(result), "sources": source_index(sources, by_id)},
        citations=citations(sources, by_id),
        warnings=warnings,
    )
