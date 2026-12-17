"""Scenarios stage: base, upside and downside cases with their cash runway and funding need.

1. The base case is the forecast stage's build, from the same approved drivers and base
   overrides, so it matches the approved forecast.
2. Upside and downside are the base inputs moved by stated adjustments
   (``fin_engine.scenarios.DEFAULT_ADJUSTMENTS``), then a person's overrides for that scenario.
   A driver with a cited management target runs at the target in the upside and at its own
   value in the downside, while the base case climbs from one to the other.
   The same engine builds each case, so every case ties and is checked like the base.
3. Code compares the cases (runway, funding need, when EBITDA turns positive) and warns when a
   case contradicts its name (an upside that needs more funding than the base).
4. Optionally, one model call explains the differences, with every number written as a metric
   id that code replaces, as in the forecast commentary.
"""

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from agents.contracts import StageName, StageOutput
from agents.facts import FactRecord, citations, source_index
from agents.forecast import DriverInput, ForecastConfig, ForecastResult
from agents.forecast import build as build_base
from agents.forecast import payload as forecast_payload
from agents.forecast.schemas import Commentary
from agents.forecast.stage import Metric, format_value, render_point, targets
from agents.historicals import HistoricalsResult, statement_tolerance
from agents.llm import LLMUsage, StructuredLLM, TextPart
from agents.scenarios import prompts
from fin_engine import DriverKey, Override, Severity, Unit
from fin_engine.forecast import (
    INPUT_SPECS,
    FLine,
    Forecast,
    ForecastPeriod,
    Input,
    InputOrigin,
    build_forecast,
)
from fin_engine.scenarios import (
    Adjustment,
    ScenarioCheck,
    ScenarioName,
    ordering_checks,
    scenario_inputs,
    with_targets,
)

CENT = Decimal("0.01")
LABELS = {
    ScenarioName.BASE: "Base",
    ScenarioName.UPSIDE: "Upside",
    ScenarioName.DOWNSIDE: "Downside",
}
ORDER = (ScenarioName.BASE, ScenarioName.UPSIDE, ScenarioName.DOWNSIDE)
InputOverrides = Mapping[tuple[Input, str | None], Override]


@dataclass
class ScenariosResult:
    cases: dict[ScenarioName, ForecastResult]
    ordering: list[ScenarioCheck]
    adjustments: dict[ScenarioName, tuple[Adjustment, ...]] = field(default_factory=dict)
    commentary: list[str] = field(default_factory=list)
    rejected: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    usage: list[LLMUsage] = field(default_factory=list)

    @property
    def base(self) -> ForecastResult:
        return self.cases[ScenarioName.BASE]

    @property
    def currency(self) -> str | None:
        return self.base.currency


def build(
    historicals: HistoricalsResult,
    drivers: Mapping[DriverKey, DriverInput],
    records: Sequence[FactRecord],
    *,
    base_overrides: InputOverrides | None = None,
    scenario_overrides: Mapping[ScenarioName, InputOverrides] | None = None,
) -> ScenariosResult:
    """The three cases, without commentary. Raises ``ValueError`` for an invalid override."""
    scenario_overrides = scenario_overrides or {}
    if scenario_overrides.get(ScenarioName.BASE):
        msg = "The base case is changed through the forecast's overrides"
        raise ValueError(msg)
    base = build_base(historicals, drivers, records, overrides=base_overrides)
    actual = historicals.historicals.years[-1]
    tolerance = statement_tolerance(records)
    cases = {ScenarioName.BASE: base}
    values = {key: d.value for key, d in drivers.items()}
    adjustments = {name: with_targets(name, values, targets(drivers)) for name in ORDER}
    for name in (ScenarioName.UPSIDE, ScenarioName.DOWNSIDE):
        inputs = scenario_inputs(
            base.forecast.inputs,
            name,
            adjustments=adjustments[name],
            overrides=scenario_overrides.get(name),
        )
        forecast = build_forecast(actual, inputs, tolerance=tolerance)
        cases[name] = ForecastResult(forecast, base.currency, base.drivers, base.h1)
    ordering = ordering_checks({name: case.forecast for name, case in cases.items()})
    return ScenariosResult(cases, ordering, adjustments, notes=list(base.notes))


# --- Comparison ------------------------------------------------------------------------------


def _first_year(f: Forecast, test: Callable[[ForecastPeriod], bool]) -> str | None:
    return next((p.label for p in f.years if test(p)), None)


def summary(f: Forecast) -> dict[str, Any]:
    """What a CFO compares across cases (amounts as Decimal)."""
    last = f.years[-1]
    funding = f.funding
    return {
        "last_year": last.label,
        "revenue": last[FLine.REVENUE],
        "ebitda": last[FLine.EBITDA],
        "ebitda_margin": last[FLine.EBITDA] / last[FLine.REVENUE] if last[FLine.REVENUE] else None,
        "net_income": last[FLine.NET_INCOME],
        "closing_cash": last[FLine.CASH],
        "total_equity": last[FLine.TOTAL_EQUITY],
        "peak_funding": funding.peak_funding,
        "peak_funding_period": funding.peak_funding_period,
        "equity_raised": funding.equity_raised,
        "peak_debt": funding.peak_debt,
        "first_funding_period": funding.first_funding_period,
        "cash_out_period": funding.cash_out_period,
        "runway_months": funding.runway_months,
        "ebitda_positive_in": _first_year(f, lambda p: p[FLine.EBITDA] > 0),
        "free_cash_flow_positive_in": _first_year(f, lambda p: p[FLine.FREE_CASH_FLOW] > 0),
    }


# --- Commentary ------------------------------------------------------------------------------


def metrics(result: ScenariosResult) -> dict[str, Metric]:
    found: list[Metric] = []
    for name in ORDER:
        s = summary(result.cases[name].forecast)
        tag = f"{LABELS[name]} {s['last_year']}"
        found += [
            Metric(f"{LABELS[name]} revenue {s['last_year']}", s["revenue"], Unit.AMOUNT),
            Metric(f"{tag} EBITDA", s["ebitda"], Unit.AMOUNT),
            Metric(f"{tag} net income", s["net_income"], Unit.AMOUNT),
            Metric(f"{LABELS[name]} peak funding need", s["peak_funding"], Unit.AMOUNT),
            Metric(f"{LABELS[name]} new equity raised", s["equity_raised"], Unit.AMOUNT),
        ]
        if s["ebitda_margin"] is not None:
            found.append(Metric(f"{tag} EBITDA margin", s["ebitda_margin"], Unit.RATIO))
        if s["runway_months"] is not None:
            found.append(
                Metric(
                    f"{LABELS[name]} months until cash would run out without funding",
                    s["runway_months"],
                    Unit.COUNT,
                    1,
                )
            )
    for name in (ScenarioName.UPSIDE, ScenarioName.DOWNSIDE):
        case = result.cases[name].forecast.inputs
        for key in Input:
            first = case.values[key][0]
            base_first = result.base.forecast.inputs.values[key][0]
            if first.value != base_first.value:
                found.append(
                    Metric(
                        f"{LABELS[name]} input {key.value.replace('_', ' ')} "
                        f"{case.years[0]} ({first.origin.value})",
                        first.value,
                        INPUT_SPECS[key].unit,
                    )
                )
    return {f"M{i}": m for i, m in enumerate(found, start=1)}


def facts(result: ScenariosResult) -> list[str]:
    out = []
    for name in ORDER:
        s = summary(result.cases[name].forecast)
        out.append(
            f"{LABELS[name]}: cash falls below the minimum in "
            f"{s['first_funding_period'] or 'never within the forecast'}; cash would run out "
            f"without funding in {s['cash_out_period'] or 'never within the forecast'}; EBITDA "
            f"first positive in {s['ebitda_positive_in'] or 'never within the forecast'}"
        )
    for name in (ScenarioName.UPSIDE, ScenarioName.DOWNSIDE):
        notes = {
            v.note
            for row in result.cases[name].forecast.inputs.values.values()
            for v in row
            if v.note and v.origin in {InputOrigin.SCENARIO, InputOrigin.OVERRIDE}
        }
        out += [f"{LABELS[name]} assumption: {n}" for n in sorted(notes)]
    out += [f"Check: {c.metric} is {'' if c.passed else 'NOT '}ordered" for c in result.ordering]
    return out


def _render(table: Mapping[str, Metric], result: ScenariosResult, errors: Sequence[str]) -> str:
    lines = [f"Currency: {result.currency or 'unknown'}", "", "## Metrics"]
    lines += [
        f"{{{mid}}} {m.name} = {format_value(m.value, m.unit, result.currency, m.decimals)}"
        for mid, m in table.items()
    ]
    lines += ["", "## Facts computed by code (state these as given; do not infer others)"]
    lines += [f"- {fact}" for fact in facts(result)]
    if errors:
        lines += ["", "## Problems with your previous answer (fix or drop these points)"]
        lines += [f"- {e}" for e in errors]
    return "\n".join(lines)


async def explain(llm: StructuredLLM, result: ScenariosResult, config: ForecastConfig) -> None:
    table = metrics(result)
    errors: list[str] = []
    for _attempt in range(1 + config.retries_on_invalid):
        answer = await llm.parse(
            model=config.model,
            system=prompts.COMMENTARY.format(max_points=config.max_points),
            content=[TextPart(_render(table, result, errors))],
            output_type=Commentary,
            max_tokens=config.max_tokens,
            effort=config.effort,
        )
        result.usage.append(answer.usage)
        points, errors = [], []
        for point in answer.output.points[: config.max_points]:
            try:
                points.append(render_point(point.text, table, result.currency))
            except ValueError as exc:
                errors.append(f"{point.text[:80]!r}: {exc}")
        result.commentary = points
        if not errors:
            break
    result.rejected = errors


async def run_stage(
    llm: StructuredLLM | None,
    historicals: HistoricalsResult,
    drivers: Mapping[DriverKey, DriverInput],
    records: Sequence[FactRecord],
    *,
    base_overrides: InputOverrides | None = None,
    scenario_overrides: Mapping[ScenarioName, InputOverrides] | None = None,
    config: ForecastConfig | None = None,
) -> ScenariosResult:
    result = build(
        historicals,
        drivers,
        records,
        base_overrides=base_overrides,
        scenario_overrides=scenario_overrides,
    )
    if llm is not None:
        try:
            await explain(llm, result, config or ForecastConfig())
        except Exception as exc:  # the cases do not depend on the commentary
            result.notes.append(f"Commentary unavailable: {type(exc).__name__}: {exc}"[:300])
    return result


# --- Serialisation ---------------------------------------------------------------------------


RATIO = Decimal("0.0001")
_RATIOS = frozenset({"ebitda_margin"})
_COUNTS = frozenset({"runway_months"})


def _jsonable(key: str, value: Any) -> Any:
    if not isinstance(value, Decimal):
        return value
    step = RATIO if key in _RATIOS else Decimal("0.1") if key in _COUNTS else CENT
    return str(value.quantize(step))


def checks(result: ScenariosResult) -> list[dict[str, Any]]:
    """One check per case: all its statement checks pass (the detail lives in its payload)."""
    out = []
    for name in ORDER:
        f = result.cases[name].forecast
        failed = [c for c in f.checks if not c.passed]
        out.append(
            {
                "name": f"{name.value}_statements_tie",
                "passed": not failed,
                "difference": str(len(failed)),
                "detail": f"{LABELS[name]}: {len(f.checks) - len(failed)}/{len(f.checks)} "
                "checks pass (balance sheet, cash, budget)",
            }
        )
    return out


def warnings(result: ScenariosResult) -> list[str]:
    out = [
        f"Cases are not ordered by {c.metric}: {c.detail}" for c in result.ordering if not c.passed
    ]
    for name in ORDER:
        out += [
            f"{LABELS[name]}: {i.message}"
            for i in result.cases[name].forecast.issues
            if i.severity is Severity.ERROR
        ]
    return out


def payload(result: ScenariosResult) -> dict[str, Any]:
    return {
        "currency": result.currency,
        "scenarios": [
            {
                "name": name.value,
                "label": LABELS[name],
                "adjustments": [
                    {
                        "input": a.input.value,
                        "delta": str(a.delta),
                        "level": None if a.level is None else str(a.level),
                        "note": a.note,
                    }
                    for a in result.adjustments.get(name, ())
                ],
                "summary": {
                    k: _jsonable(k, v) for k, v in summary(result.cases[name].forecast).items()
                },
                "forecast": forecast_payload(result.cases[name]),
            }
            for name in ORDER
        ],
        "ordering": [
            {"metric": c.metric, "passed": c.passed, "detail": c.detail} for c in result.ordering
        ],
        "checks": checks(result),
        "notes": result.notes,
        "warnings": warnings(result),
        "commentary": result.commentary,
        "rejected_commentary": result.rejected,
    }


def stage_output(result: ScenariosResult, records: Sequence[FactRecord]) -> StageOutput:
    by_id = {str(r.id): r for r in records}
    h1 = result.base.h1
    sources = [h1.source] if h1 else []
    sources += [s for t in targets(result.base.drivers).values() for s in t.sources]
    notes = [f"Commentary point dropped: {e}" for e in result.rejected]
    return StageOutput(
        stage=StageName.SCENARIOS,
        payload={**payload(result), "sources": source_index(sources, by_id)},
        citations=citations(sources, by_id),
        warnings=list(dict.fromkeys([*warnings(result), *result.notes, *notes])),
    )
