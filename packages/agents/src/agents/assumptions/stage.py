"""Assumptions stage: forecast drivers, each traced to its source.

1. Code computes baseline drivers from the approved historicals (``fin_engine.drivers``), so
   each one cites the facts behind the lines it was computed from.
2. One LLM call reviews them against the narrative evidence (guidance, targets, one-offs,
   KPIs) and proposes changes and risks, citing evidence ids.
3. Code validates every proposal: known driver, parsable value within bounds, and only ids of
   facts whose quote was found on the page. Invalid proposals are sent back once with the
   errors; whatever is still invalid is dropped and reported.
4. A person reviews; overrides replace values and keep the reason, author and the baseline.

A single call is enough while the evidence fits in one prompt (tens of facts per company). The
tool-using loop described in ADR 0003 is the path if that stops being true.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any

from agents.assumptions import prompts
from agents.assumptions.config import AssumptionsConfig
from agents.assumptions.schemas import DriverProposal, DriverReview
from agents.contracts import StageName, StageOutput
from agents.facts import CITABLE_QUOTES, FactRecord, citations, source_index
from agents.historicals import HistoricalsResult
from agents.ingestion.schemas import FactKind
from agents.llm import LLMUsage, StructuredLLM, TextPart
from docproc import Scale, find_amount
from fin_engine import (
    DRIVER_SPECS,
    CheckResult,
    Driver,
    DriverKey,
    Method,
    Override,
    Target,
    Unit,
    apply_document_value,
    apply_override,
    apply_target,
    baseline_drivers,
)

HUNDRED = Decimal(100)
MAX_TARGET_HORIZON = 10  # years after the last actual year


@dataclass(frozen=True, slots=True)
class Risk:
    text: str
    sources: tuple[str, ...]


@dataclass
class AssumptionsResult:
    drivers: list[Driver]
    risks: list[Risk] = field(default_factory=list)
    rejected: list[str] = field(default_factory=list)  # invalid proposals, for review
    usage: list[LLMUsage] = field(default_factory=list)


# --- Evidence shown to the model -------------------------------------------------------------


def evidence(records: Sequence[FactRecord], limit: int) -> dict[str, FactRecord]:
    """Citable narrative and KPI facts under short ids (models copy ``F12`` reliably, UUIDs not).

    Statement line items are not repeated: the model sees them through the drivers and KPIs.
    """
    picked = [
        r
        for r in records
        if r.status in CITABLE_QUOTES and r.fact.kind in {FactKind.NARRATIVE, FactKind.KPI}
    ]
    # Most recent documents first, so the limit drops the oldest evidence.
    picked.sort(key=lambda r: r.document_period_end or r.period_end or date.min, reverse=True)
    return {f"F{i}": r for i, r in enumerate(picked[:limit], start=1)}


def _show_value(key: DriverKey, value: Decimal) -> str:
    unit = DRIVER_SPECS[key].unit
    if unit is Unit.RATIO:
        return f"{(value * HUNDRED).quantize(Decimal('0.1'))} %"
    return f"{value.quantize(Decimal(1)):,} {unit.value}"


def _render(
    drivers: Sequence[Driver],
    historicals: HistoricalsResult,
    facts: Mapping[str, FactRecord],
    errors: Sequence[str],
) -> str:
    last = historicals.historicals.years[-1].label
    lines = [
        f"Currency: {historicals.currency or 'unknown'}",
        f"Last actual year: {last}; the forecast starts the year after",
        "",
        "## Drivers (computed)",
    ]
    for d in drivers:
        spec = DRIVER_SPECS[d.key]
        warn = f" WARNING: {'; '.join(d.warnings)}" if d.warnings else ""
        unit = "percent" if spec.unit is Unit.RATIO else spec.unit.value
        lines.append(
            f"- {d.key.value} [{unit}] = {_show_value(d.key, d.value)}. {d.rationale}.{warn}"
        )
    missing = [k.value for k in DriverKey if k not in {d.key for d in drivers}]
    lines += ["", f"Drivers without historical data: {', '.join(missing) or 'none'}"]
    lines += ["", "## Historical KPIs"]
    for yk in historicals.kpis:
        shown = ", ".join(f"{k.value}={v:.3f}" for k, v in yk.values.items())
        lines.append(f"- {yk.label}: {shown or 'not available'}")
    lines += ["", "## Evidence"]
    for fid, r in facts.items():
        f = r.fact
        what = f.text or f.label
        value = f" value={f.value} {f.unit} ({f.scale.value})" if f.value else ""
        lines.append(
            f"[{fid}] {r.document_type.value}, period {f.period_end or 'n/a'}, page "
            f'{f.page_number}: {what}.{value} Quote: "{f.quote}"'
        )
    if errors:
        lines += ["", "## Problems with your previous answer (fix or drop these proposals)"]
        lines += [f"- {e}" for e in errors]
    return "\n".join(lines)


# --- Validation ------------------------------------------------------------------------------


def _printed_in(value: Decimal, key: DriverKey, cited: Sequence[FactRecord]) -> bool:
    """True if the proposed number (as a percent for ratios) is printed in a cited fact."""
    shown = value * HUNDRED if DRIVER_SPECS[key].unit is Unit.RATIO else value
    for r in cited:
        if r.amount is not None and abs(r.amount) == abs(shown):
            return True
        text = " ".join(t for t in (r.fact.quote, r.fact.text, r.fact.value) if t)
        if find_amount(shown, text, Scale.UNITS) or find_amount(shown, text, r.fact.scale):
            return True
    return False


def _parse_value(proposal: DriverProposal) -> Decimal:
    value = Decimal(proposal.value.replace(",", "").replace("%", "").strip())
    if DRIVER_SPECS[proposal.driver].unit is Unit.RATIO:
        value /= HUNDRED
    return value


def _apply_target(
    proposal: DriverProposal,
    value: Decimal,
    cited: Sequence[FactRecord],
    drivers: dict[DriverKey, Driver],
    last_year: int,
) -> str | None:
    name = proposal.driver.value
    year = proposal.target_year
    assert year is not None  # noqa: S101 - the caller checks
    if not last_year < year <= last_year + MAX_TARGET_HORIZON:
        return f"{name}: target year {year} must be after FY{last_year} and within 10 years"
    if not _printed_in(value, proposal.driver, cited):
        return f"{name}: a target must be a number printed in the cited evidence"
    current = drivers.get(proposal.driver)
    if current is None:
        return f"{name}: no computed value for the target to climb from"
    target = Target(value, year, proposal.rationale, tuple(str(r.id) for r in cited))
    try:
        drivers[proposal.driver] = apply_target(current, target)
    except ValueError as exc:
        return f"{name}: {exc}"
    return None


def _apply_proposal(
    proposal: DriverProposal,
    drivers: dict[DriverKey, Driver],
    facts: Mapping[str, FactRecord],
    last_year: int,
) -> str | None:
    """Apply a valid proposal in place; return the reason it is invalid otherwise."""
    name = proposal.driver.value
    unknown = [i for i in proposal.fact_ids if i not in facts]
    if not proposal.fact_ids:
        return f"{name}: cites no evidence"
    if unknown:
        return f"{name}: unknown evidence ids {', '.join(unknown)}"
    try:
        value = _parse_value(proposal)
    except InvalidOperation:
        return f"{name}: value {proposal.value!r} is not a number"
    cited = [facts[i] for i in proposal.fact_ids]
    if proposal.target_year is not None:
        return _apply_target(proposal, value, cited, drivers, last_year)
    sources = [str(r.id) for r in cited]
    method = Method.DOCUMENT if _printed_in(value, proposal.driver, cited) else Method.JUDGEMENT
    current = drivers.get(proposal.driver) or Driver(
        key=proposal.driver, value=value, method=method, rationale="", sources=()
    )
    try:
        updated = apply_document_value(current, value, proposal.rationale, sources, method=method)
    except ValueError as exc:
        return f"{name}: {exc}"
    if proposal.driver not in drivers:  # new driver: there is no historical baseline
        updated = replace(updated, baseline=None)
    if method is Method.JUDGEMENT:
        updated = replace(
            updated,
            warnings=(
                "Model judgement: the cited documents support the reasoning but do not state "
                "this number; review it",
            ),
        )
    drivers[proposal.driver] = updated
    return None


def _apply_review(
    review: DriverReview,
    baseline: Sequence[Driver],
    facts: Mapping[str, FactRecord],
    last_year: int,
) -> tuple[list[Driver], list[Risk], list[str]]:
    drivers = {d.key: d for d in baseline}
    errors = []
    seen: set[tuple[DriverKey, bool]] = set()
    # Values first, so a target attaches to the driver's final value.
    proposals = sorted(review.proposals, key=lambda p: p.target_year is not None)
    for proposal in proposals:
        kind = (proposal.driver, proposal.target_year is not None)
        if kind in seen:
            errors.append(f"{proposal.driver.value}: proposed more than once")
            continue
        seen.add(kind)
        error = _apply_proposal(proposal, drivers, facts, last_year)
        if error:
            errors.append(error)
    risks = []
    for note in review.risks:
        ids = [i for i in note.fact_ids if i in facts]
        if ids:
            risks.append(Risk(note.text, tuple(str(facts[i].id) for i in ids)))
        else:
            errors.append(f"risk {note.text[:60]!r}: cites no valid evidence")
    ordered = [drivers[k] for k in DriverKey if k in drivers]
    return ordered, risks, errors


# --- Stage -----------------------------------------------------------------------------------


async def run_stage(
    llm: StructuredLLM | None,
    historicals: HistoricalsResult,
    records: Sequence[FactRecord],
    config: AssumptionsConfig | None = None,
) -> AssumptionsResult:
    """Baseline drivers, reviewed by the model when ``llm`` is given."""
    config = config or AssumptionsConfig()
    baseline = baseline_drivers(historicals.historicals, historicals.kpis)
    facts = evidence(records, config.max_evidence)
    result = AssumptionsResult(drivers=baseline)
    if llm is None or not facts:
        return result

    errors: list[str] = []
    for _attempt in range(1 + config.retries_on_invalid):
        answer = await llm.parse(
            model=config.model,
            system=prompts.REVIEW,
            content=[TextPart(_render(baseline, historicals, facts, errors))],
            output_type=DriverReview,
            max_tokens=config.max_tokens,
            effort=config.effort,
        )
        result.usage.append(answer.usage)
        result.drivers, result.risks, errors = _apply_review(
            answer.output, baseline, facts, historicals.historicals.years[-1].end.year
        )
        if not errors:
            break
    result.rejected = errors
    return result


def apply_overrides(
    drivers: Sequence[Driver], overrides: Mapping[DriverKey, Override]
) -> list[Driver]:
    """Apply people's overrides; raises ``ValueError`` for an unknown driver or bad value."""
    by_key = {d.key: d for d in drivers}
    for key, override in overrides.items():
        if key not in by_key:
            msg = f"No driver {key.value} to override"
            raise ValueError(msg)
        by_key[key] = apply_override(by_key[key], override)
    return [by_key[k] for k in DriverKey if k in by_key]


def citation_check(drivers: Sequence[Driver], records: Sequence[FactRecord]) -> CheckResult:
    """Every driver cites at least one document (or, for an override, a person's reason)."""
    by_id = {str(r.id): r for r in records}
    uncited = [
        d.key.value for d in drivers if d.override is None and not citations(d.sources, by_id)
    ]
    return CheckResult(
        name="every_driver_cites_a_source",
        passed=not uncited,
        difference=Decimal(len(uncited)),
        detail=f"Without a citation: {', '.join(uncited)}" if uncited else "All drivers cited",
    )


def payload(result: AssumptionsResult) -> dict[str, Any]:
    def driver(d: Driver) -> dict[str, Any]:
        return {
            "key": d.key.value,
            "description": DRIVER_SPECS[d.key].description,
            "unit": d.unit.value,
            "value": str(d.value),
            "baseline": None if d.baseline is None else str(d.baseline),
            "method": d.method.value,
            "rationale": d.rationale,
            "sources": list(d.sources),
            "basis": list(d.basis),
            "warnings": list(d.warnings),
            "target": None
            if d.target is None
            else {
                "value": str(d.target.value),
                "year": d.target.label,
                "rationale": d.target.rationale,
                "sources": list(d.target.sources),
            },
            "override": None
            if d.override is None
            else {
                "value": str(d.override.amount),
                "reason": d.override.reason,
                "author": d.override.author,
            },
        }

    return {
        "drivers": [driver(d) for d in result.drivers],
        "risks": [{"text": r.text, "sources": list(r.sources)} for r in result.risks],
        "rejected": result.rejected,
    }


def stage_output(result: AssumptionsResult, records: Sequence[FactRecord]) -> StageOutput:
    by_id = {str(r.id): r for r in records}
    sources = [s for d in result.drivers for s in d.sources]
    sources += [s for d in result.drivers if d.target for s in d.target.sources]
    sources += [s for r in result.risks for s in r.sources]
    check = citation_check(result.drivers, records)
    warnings = [f"{d.key.value}: {w}" for d in result.drivers for w in d.warnings]
    warnings += [f"Rejected proposal: {e}" for e in result.rejected]
    if not check.passed:
        warnings.append(check.detail)
    return StageOutput(
        stage=StageName.ASSUMPTIONS,
        payload={
            **payload(result),
            "sources": source_index(sources, by_id),
            "checks": [{"name": check.name, "passed": check.passed, "detail": check.detail}],
        },
        citations=citations(sources, by_id),
        warnings=warnings,
    )
