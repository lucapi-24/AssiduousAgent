"""Report stage: a board deck of four slides from the approved plan.

1. Code reads the approved outputs (historicals, drivers, scenarios with the approved base
   forecast) and lays out every slide: headline figures, the plan table, scenario comparison,
   runway, funding need and the key assumptions with their sources (``content``).
2. Optionally, one model call writes the headline, summary, funding and risk points. As in the
   forecast commentary, every number is a metric id that code replaces, so the deck cannot show
   a number the model typed. Points that break the rule are sent back once, then dropped; a
   section left empty falls back to sentences written by code.
3. A person reviews the slides, may rewrite the narrative, and approves. The PowerPoint file is
   rendered from the stored deck when it is downloaded (``render``).
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Any, Literal

from agents.contracts import StageName, StageOutput
from agents.forecast.stage import Metric, format_value, render_point
from agents.llm import LLMUsage, StructuredLLM, TextPart
from agents.report import prompts
from agents.report.config import ReportConfig
from agents.report.content import (
    SCENARIO_ORDER,
    ApprovedPlan,
    Figures,
    Narrative,
    build_deck,
    citation,
    code_narrative,
    figures,
    margin_trend,
)
from agents.report.schemas import ReportNarrative
from agents.report.spec import MAX_SLIDES, Deck
from fin_engine import Unit

Section = Literal["headline", "summary", "funding", "risks"]
SECTIONS: tuple[Section, ...] = ("headline", "summary", "funding", "risks")
Origin = Literal["model", "code", "edited"]


@dataclass
class ReportResult:
    plan: ApprovedPlan
    figures: Figures
    narrative: Narrative
    origins: dict[Section, Origin]
    rejected: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    usage: list[LLMUsage] = field(default_factory=list)
    edited_by: str | None = None

    @property
    def deck(self) -> Deck:
        return build_deck(self.plan, self.figures, self.narrative)


def build(plan: ApprovedPlan) -> ReportResult:
    """The deck with code-written narrative. Raises ``PlanError`` if the plan is incomplete."""
    f = figures(plan)
    return ReportResult(plan, f, code_narrative(plan, f), dict.fromkeys(SECTIONS, "code"))


def edit(result: ReportResult, changes: Mapping[Section, str | Sequence[str]], author: str) -> None:
    """Apply a person's rewrite of narrative sections (in place)."""
    values: dict[str, Any] = {}
    for section, text in changes.items():
        if section == "headline":
            values["headline"] = str(text).strip()
        else:
            values[section] = [p.strip() for p in text if p.strip()]
        result.origins[section] = "edited"
    result.narrative = replace(result.narrative, **values)
    result.edited_by = author


# --- Narrative -------------------------------------------------------------------------------


def metrics(f: Figures) -> dict[str, Metric]:
    found = [
        Metric(f"revenue {f.actual.label} (actual)", f.actual.revenue, Unit.AMOUNT)
        if f.actual.revenue is not None
        else None,
        Metric(f"revenue {f.last.label} (base case)", f.last.revenue, Unit.AMOUNT)
        if f.last.revenue is not None
        else None,
        Metric(f"EBITDA {f.actual.label} (actual)", f.actual.ebitda, Unit.AMOUNT)
        if f.actual.ebitda is not None
        else None,
        Metric(f"EBITDA {f.last.label} (base case)", f.last.ebitda, Unit.AMOUNT)
        if f.last.ebitda is not None
        else None,
        Metric(f"cash at the end of {f.actual.label}", f.actual.cash, Unit.AMOUNT)
        if f.actual.cash is not None
        else None,
    ]
    if (growth := f.revenue_cagr) is not None:
        found.append(Metric("revenue growth a year over the plan (base case)", growth, Unit.RATIO))
    if f.actual.ebitda_margin is not None:
        found.append(
            Metric(f"EBITDA margin {f.actual.label} (actual)", f.actual.ebitda_margin, Unit.RATIO)
        )
    if f.last.ebitda_margin is not None:
        found.append(
            Metric(f"EBITDA margin {f.last.label} (base case)", f.last.ebitda_margin, Unit.RATIO)
        )
    for name in SCENARIO_ORDER:
        case = f.cases[name]
        for key, what in (
            ("peak_funding", "peak funding need"),
            ("equity_raised", "new equity raised over the plan"),
            ("peak_debt", "peak debt drawn"),
            ("revenue", f"revenue {f.last.label}"),
        ):
            if (value := case.amount(key)) is not None:
                found.append(Metric(f"{case.label} case {what}", value, Unit.AMOUNT))
        if (months := case.amount("runway_months")) is not None:
            found.append(
                Metric(
                    f"{case.label} case months until cash would run out without funding",
                    months,
                    Unit.COUNT,
                    1,
                )
            )
    return {f"M{i}": m for i, m in enumerate((m for m in found if m is not None), start=1)}


def facts(plan: ApprovedPlan, f: Figures) -> list[str]:
    out = []
    if trend := margin_trend(f):
        out.append(f"Base case, {f.actual.label} to {f.last.label}: {trend}")
    for name in SCENARIO_ORDER:
        s = f.cases[name].summary
        never = "never within the plan"
        out.append(
            f"{f.cases[name].label} case: cash falls below the buffer in "
            f"{s.get('first_funding_period') or never}; cash would run out without funding in "
            f"{s.get('cash_out_period') or never}; EBITDA first positive in "
            f"{s.get('ebitda_positive_in') or never}; peak funding need in "
            f"{s.get('peak_funding_period') or never}"
        )
    base = f.cases["base"]
    equity, debt = base.amount("equity_raised") or 0, base.amount("peak_debt") or 0
    out.append(
        "Base case funding is raised as "
        + (
            "new equity"
            if equity and not debt
            else "debt"
            if debt and not equity
            else "equity and debt"
            if equity and debt
            else "nothing (not needed)"
        )
    )
    out.append("Funding is sized by the model to keep a minimum cash buffer; it is not committed")
    out += [
        f"Risk R{i} noted in the documents: {r['text']}"
        for i, r in enumerate(plan.assumptions.get("risks", []), start=1)
    ]
    out += [
        "Driver set by analyst judgement, not stated in the documents: "
        + d["key"].replace("_", " ")
        for d in plan.assumptions.get("drivers", [])
        if d.get("method") == "judgement"
    ]
    out += [
        f"Driver changed by a person in review: {d['key'].replace('_', ' ')}"
        for d in plan.assumptions.get("drivers", [])
        if d.get("method") == "override"
    ]
    for case in (f.cases["upside"], f.cases["downside"]):
        out += [f"{case.label} assumption: {a['note']}" for a in case.adjustments]
    out += [f"Plan caveat: {w}" for w in plan.scenarios.get("warnings", [])[:5]]
    return out


def _render(
    table: Mapping[str, Metric], plan: ApprovedPlan, f: Figures, errors: Sequence[str]
) -> str:
    lines = [f"Company: {plan.company}", f"Currency: {f.currency or 'unknown'}", "", "## Metrics"]
    lines += [
        f"{{{mid}}} {m.name} = {format_value(m.value, m.unit, f.currency, m.decimals)}"
        for mid, m in table.items()
    ]
    lines += ["", "## Facts computed by code (state these as given; do not infer others)"]
    lines += [f"- {fact}" for fact in facts(plan, f)]
    if errors:
        lines += ["", "## Problems with your previous answer (fix or drop these points)"]
        lines += [f"- {e}" for e in errors]
    return "\n".join(lines)


def _check(text: str, table: Mapping[str, Metric], f: Figures, config: ReportConfig) -> str:
    rendered = render_point(text, table, f.currency)
    if len(rendered) > config.max_point_chars:
        msg = f"too long for a slide ({len(rendered)} characters, at most {config.max_point_chars})"
        raise ValueError(msg)
    return rendered


def _cite_risk(plan: ApprovedPlan, text: str, risk_id: str | None) -> str:
    """Add the page of the documented risk the point is about, if it names one."""
    risks = list(plan.assumptions.get("risks", []))
    number = (risk_id or "").strip().upper().removeprefix("R")
    if not number.isdigit() or not 1 <= int(number) <= len(risks):
        return text
    cited = citation(plan, risks[int(number) - 1].get("sources", []))
    return f"{text.rstrip('.')} ({cited})." if cited else text


def _review(
    answer: ReportNarrative,
    table: Mapping[str, Metric],
    plan: ApprovedPlan,
    f: Figures,
    config: ReportConfig,
) -> tuple[dict[Section, list[str]], list[str]]:
    sections: dict[Section, list[str]] = {}
    errors: list[str] = []
    raw: dict[Section, list[str]] = {
        "headline": [answer.headline],
        "summary": [p.text for p in answer.summary[: config.max_points]],
        "funding": [p.text for p in answer.funding[:1]],  # one sentence: the slide's message
        "risks": [p.text for p in answer.risks[: config.max_points]],
    }
    risk_ids = [p.risk_id for p in answer.risks[: config.max_points]]
    for section, texts in raw.items():
        kept = []
        for i, text in enumerate(texts):
            try:
                point = _check(text, table, f, config)
            except ValueError as exc:
                errors.append(f"{section} {text[:80]!r}: {exc}")
                continue
            kept.append(_cite_risk(plan, point, risk_ids[i]) if section == "risks" else point)
        sections[section] = kept
    return sections, errors


async def explain(llm: StructuredLLM, result: ReportResult, config: ReportConfig) -> None:
    """Replace the code-written narrative with the model's, section by section (in place)."""
    table = metrics(result.figures)
    errors: list[str] = []
    sections: dict[Section, list[str]] = {}
    for _attempt in range(1 + config.retries_on_invalid):
        answer = await llm.parse(
            model=config.model,
            system=prompts.NARRATIVE.format(max_points=config.max_points),
            content=[TextPart(_render(table, result.plan, result.figures, errors))],
            output_type=ReportNarrative,
            max_tokens=config.max_tokens,
            effort=config.effort,
        )
        result.usage.append(answer.usage)
        sections, errors = _review(answer.output, table, result.plan, result.figures, config)
        if not errors:
            break
    result.rejected = errors
    values: dict[str, Any] = {}
    for section, points in sections.items():
        if not points:
            continue  # keep the code-written section
        values[section] = points[0] if section == "headline" else points
        result.origins[section] = "model"
    result.narrative = replace(result.narrative, **values)


async def run_stage(
    llm: StructuredLLM | None, plan: ApprovedPlan, config: ReportConfig | None = None
) -> ReportResult:
    result = build(plan)
    if llm is not None:
        try:
            await explain(llm, result, config or ReportConfig())
        except Exception as exc:  # the deck stands with code-written sentences
            result.notes.append(f"Narrative unavailable: {type(exc).__name__}: {exc}"[:300])
    return result


# --- Serialisation ---------------------------------------------------------------------------


def checks(result: ReportResult) -> list[dict[str, Any]]:
    deck = result.deck
    scenario_checks = list(result.plan.scenarios.get("checks", []))
    failed = [c for c in scenario_checks if not c.get("passed", True)]
    inputs = result.figures.cases["base"].forecast.get("inputs", [])
    drivers = {d["key"]: d for d in result.plan.assumptions.get("drivers", [])}
    uncited = [
        i["key"]
        for i in inputs
        if i["values"]
        and i["values"][0]["origin"] == "driver"
        and not (drivers.get(i["key"]) or {}).get("sources")
    ]
    return [
        {
            "name": "deck_under_five_slides",
            "passed": len(deck.slides) <= MAX_SLIDES,
            "difference": str(max(0, len(deck.slides) - MAX_SLIDES)),
            "detail": f"{len(deck.slides)} slides (fewer than 5 required)",
        },
        {
            "name": "plan_checks_pass",
            "passed": not failed,
            "difference": str(len(failed)),
            "detail": f"{len(scenario_checks) - len(failed)}/{len(scenario_checks)} scenario "
            "checks of the approved plan pass",
        },
        {
            "name": "drivers_cited",
            "passed": not uncited,
            "difference": str(len(uncited)),
            "detail": "Every driver in the base case cites a document"
            if not uncited
            else f"Without a citation: {', '.join(uncited)}",
        },
    ]


def payload(result: ReportResult) -> dict[str, Any]:
    n = result.narrative
    return {
        "deck": result.deck.model_dump(mode="json"),
        "narrative": {
            "headline": n.headline,
            "summary": n.summary,
            "funding": n.funding,
            "risks": n.risks,
            "origins": dict(result.origins),
            "edited_by": result.edited_by,
        },
        "checks": checks(result),
        "notes": result.notes,
        "rejected_commentary": result.rejected,
    }


def narrative_from_payload(data: Mapping[str, Any]) -> tuple[Narrative, dict[Section, Origin]]:
    """The stored narrative of a report payload (to keep it when only part is edited)."""
    n = data["narrative"]
    return (
        Narrative(n["headline"], list(n["summary"]), list(n["funding"]), list(n["risks"])),
        dict(n.get("origins", {})),
    )


def stage_output(result: ReportResult) -> StageOutput:
    warnings = [*result.notes, *(f"Narrative point dropped: {e}" for e in result.rejected)]
    failed = [c["detail"] for c in checks(result) if not c["passed"]]
    return StageOutput(
        stage=StageName.REPORT,
        payload=payload(result),
        warnings=list(dict.fromkeys([*warnings, *failed])),
    )
