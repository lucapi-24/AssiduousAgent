"""Forecast stage: a 5-year integrated forecast and the monthly budget of the first year.

1. Code resolves one value per year for every input: a person's override for this forecast,
   else the approved driver, else a stated fallback flagged for review.
2. ``fin_engine.forecast`` builds the P&L, balance sheet and cash flow, month by month for the
   budget year and yearly after it, and checks that they tie. A cash shortfall draws a funding
   facility instead of letting cash go negative; its peak is the funding need.
3. If an interim (H1) revenue figure of the last actual year was extracted, the budget follows
   that H1/H2 split, citing it; otherwise revenue ramps evenly with growth through the year.
4. Optionally, one model call explains the forecast. It writes every number as a metric id
   (``{M3}``) that code replaces with the computed value, so the commentary cannot contain a
   number the model typed. Points that break the rule are sent back once, then dropped.
"""

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Any

from agents.contracts import StageName, StageOutput
from agents.facts import USABLE_NUMBERS, FactRecord, citations, source_index
from agents.forecast import prompts
from agents.forecast.config import ForecastConfig
from agents.forecast.schemas import Commentary
from agents.historicals import HistoricalsResult, statement_tolerance
from agents.ingestion.schemas import CanonicalKey, FactKind, Statement
from agents.ingestion.verify import SOURCE_PRIORITY
from agents.llm import LLMUsage, StructuredLLM, TextPart
from fin_engine import Driver, DriverKey, Line, Override, Severity, Target, Unit
from fin_engine.forecast import (
    DRIVER_INPUTS,
    INPUT_SPECS,
    STATEMENT_OF,
    FLine,
    Forecast,
    ForecastPeriod,
    Input,
    add_months,
    build_forecast,
    resolve_inputs,
)

HALF_YEAR = 6
CENT = Decimal("0.01")
MILLION = Decimal(1_000_000)
THOUSAND = Decimal(1000)
_CURRENCY_SYMBOL = {"EUR": "€", "GBP": "£", "USD": "$"}


@dataclass(frozen=True, slots=True)
class DriverInput:
    """An approved driver as the forecast sees it: its value and how it was set."""

    value: Decimal
    method: str  # fin_engine.Method value
    target: Target | None = None  # a cited management target the base case climbs to


@dataclass(frozen=True, slots=True)
class H1Share:
    share: Decimal
    source: str  # fact id


@dataclass
class ForecastResult:
    forecast: Forecast
    currency: str | None
    drivers: Mapping[DriverKey, DriverInput]
    h1: H1Share | None = None
    notes: list[str] = field(default_factory=list)  # issues found before the engine ran
    commentary: list[str] = field(default_factory=list)
    rejected: list[str] = field(default_factory=list)  # commentary points that broke the rules
    usage: list[LLMUsage] = field(default_factory=list)


# --- Budget seasonality ----------------------------------------------------------------------


def h1_revenue_share(
    records: Sequence[FactRecord], year_end: date, year_revenue: Decimal
) -> H1Share | None:
    """Revenue of the first half of the last actual year over its full-year revenue."""
    half_end = add_months(year_end, -HALF_YEAR)
    candidates = [
        r
        for r in records
        if r.fact.kind is FactKind.LINE_ITEM
        and r.fact.statement is Statement.INCOME_STATEMENT
        and r.fact.canonical_key is CanonicalKey.REVENUE
        and r.fact.period_months == HALF_YEAR
        and r.period_end == half_end
        and r.amount is not None
        and r.status in USABLE_NUMBERS
    ]
    if not candidates or year_revenue <= 0:
        return None
    best = min(
        candidates,
        key=lambda r: (
            SOURCE_PRIORITY[r.document_type],
            -(r.document_period_end or date.min).toordinal(),
        ),
    )
    assert best.amount is not None  # noqa: S101 - filtered above
    share = abs(best.amount) / year_revenue
    return H1Share(share, str(best.id)) if 0 < share < 1 else None


# --- Build -----------------------------------------------------------------------------------


def driver_inputs(drivers: Sequence[Driver]) -> dict[DriverKey, DriverInput]:
    """The forecast's view of the assumptions stage's drivers."""
    return {d.key: DriverInput(d.value, d.method.value, d.target) for d in drivers}


def driver_inputs_from_payload(
    drivers: Sequence[Mapping[str, Any]],
) -> dict[DriverKey, DriverInput]:
    """The same, from the assumptions stage's stored payload."""
    out = {}
    for d in drivers:
        t = d.get("target")
        target = (
            None
            if not t
            else Target(
                Decimal(t["value"]),
                int(str(t["year"]).removeprefix("FY")),
                t.get("rationale", ""),
                tuple(t.get("sources", ())),
            )
        )
        out[DriverKey(d["key"])] = DriverInput(Decimal(d["value"]), d["method"], target)
    return out


def targets(drivers: Mapping[DriverKey, DriverInput]) -> dict[DriverKey, Target]:
    return {key: d.target for key, d in drivers.items() if d.target is not None}


def build(
    historicals: HistoricalsResult,
    drivers: Mapping[DriverKey, DriverInput],
    records: Sequence[FactRecord],
    *,
    overrides: Mapping[tuple[Input, str | None], Override] | None = None,
) -> ForecastResult:
    """The forecast from the last historical year, without the model's commentary.

    Raises ``ValueError`` (``ForecastError``) when the last year cannot start a forecast or an
    override is invalid.
    """
    actual = historicals.historicals.years[-1]
    h1 = h1_revenue_share(records, actual.end, actual.value(Line.REVENUE))
    inputs, issues = resolve_inputs(
        actual,
        {key: d.value for key, d in drivers.items()},
        overrides=overrides,
        h1_revenue_share=h1.share if h1 else None,
        targets=targets(drivers),
    )
    forecast = build_forecast(actual, inputs, tolerance=statement_tolerance(records))
    notes = [i.message for i in issues if i.severity is not Severity.INFO]
    if h1 is None:
        notes.append(
            "No interim revenue for the last actual year: the budget spreads revenue over the "
            "months, growing through the year"
        )
    return ForecastResult(forecast, historicals.currency, drivers, h1, notes)


# --- Commentary ------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Metric:
    name: str
    value: Decimal
    unit: Unit
    decimals: int = 0  # for counts, e.g. months of runway


def format_value(value: Decimal, unit: Unit, currency: str | None, decimals: int = 0) -> str:
    if unit is Unit.RATIO:
        return f"{value * 100:.1f}%"
    if unit is Unit.DAYS:
        return f"{value:.0f} days"
    if unit is Unit.COUNT:
        return f"{value:,.{decimals}f}"
    sign = "-" if value < 0 else ""
    symbol = _CURRENCY_SYMBOL.get(currency or "", f"{currency} " if currency else "")
    amount = abs(value)
    if amount >= MILLION:
        shown = f"{amount / MILLION:,.2f}m"
    elif amount >= THOUSAND:
        shown = f"{amount / THOUSAND:,.0f}k"  # a board reads €998k, not €998,002
    else:
        shown = f"{amount:,.0f}"
    return f"{sign}{symbol}{shown}"


_MONTHS = "Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec"
_ALLOWED_DIGITS = re.compile(rf"FY\d{{4}}|\b(?:{_MONTHS})[a-z]* \d{{4}}\b|\bH[12]\b")
_PLACEHOLDER = re.compile(r"\{(M\d+)\}")


def _ratio(num: Decimal, den: Decimal) -> Decimal | None:
    return num / den if den else None


def metrics(result: ForecastResult) -> dict[str, Metric]:
    """The figures the commentary may quote, under short ids."""
    f = result.forecast
    found: list[Metric] = []
    columns = [f.actual, *f.years]
    for prior, period in zip([None, *columns], columns, strict=False):
        tag = f"{period.label}{' (actual)' if period is f.actual else ''}"
        found.append(Metric(f"revenue {tag}", period[FLine.REVENUE], Unit.AMOUNT))
        if prior is not None and (growth := _ratio(period[FLine.REVENUE], prior[FLine.REVENUE])):
            found.append(Metric(f"revenue growth {tag}", growth - 1, Unit.RATIO))
        if (margin := _ratio(period[FLine.EBITDA], period[FLine.REVENUE])) is not None:
            found.append(Metric(f"EBITDA margin {tag}", margin, Unit.RATIO))
        found.append(
            Metric(
                f"operating costs (cash, excl. cost of sales) {tag}",
                -period[FLine.OPERATING_COSTS],
                Unit.AMOUNT,
            )
        )
        for line in (
            FLine.EBITDA,
            FLine.NET_INCOME,
            FLine.FREE_CASH_FLOW,
            FLine.CASH,
            FLine.FUNDING_FACILITY,
        ):
            found.append(Metric(f"{line.value} {tag}", period[line], Unit.AMOUNT))
    funding = f.funding
    found.append(Metric("peak funding need", funding.peak_funding, Unit.AMOUNT))
    found.append(Metric("new equity raised over the plan", funding.equity_raised, Unit.AMOUNT))
    found.append(Metric("peak debt drawn", funding.peak_debt, Unit.AMOUNT))
    if funding.runway_months is not None:
        found.append(
            Metric(
                "months until cash would run out without funding",
                funding.runway_months,
                Unit.COUNT,
                1,
            )
        )
    for key in Input:
        values = f.inputs.values[key]
        distinct = {v.value for v in values}
        for year, value in zip(f.inputs.years, values, strict=True):
            scope = "all years" if len(distinct) == 1 else year
            name = f"input {key.value.replace('_', ' ')} {scope} ({value.origin.value})"
            found.append(Metric(name, value.value, INPUT_SPECS[key].unit))
            if len(distinct) == 1:
                break
    return {f"M{i}": m for i, m in enumerate(found, start=1)}


def _render(result: ForecastResult, table: Mapping[str, Metric], errors: Sequence[str]) -> str:
    f = result.forecast
    lines = [f"Currency: {result.currency or 'unknown'}", "", "## Metrics"]
    lines += [
        f"{{{mid}}} {m.name} = {format_value(m.value, m.unit, result.currency, m.decimals)}"
        for mid, m in table.items()
    ]
    lines += ["", "## Facts computed by code (state these as given; do not infer others)"]
    lines += [f"- {fact}" for fact in facts(f)]
    for key, driver in result.drivers.items():
        lines.append(f"- Input {key.value.replace('_', ' ')} was set by: {driver.method}")
    lines += [f"- Note: {note}" for note in result.notes]
    if errors:
        lines += ["", "## Problems with your previous answer (fix or drop these points)"]
        lines += [f"- {e}" for e in errors]
    return "\n".join(lines)


def _first(periods: Sequence[ForecastPeriod], test: Any) -> str:
    return next((p.label for p in periods if test(p)), "never within the forecast")


def facts(f: Forecast) -> list[str]:
    """Plain statements the commentary may rely on, so the model does not have to infer them."""
    years = list(f.years)
    funding = f.funding
    minimum = f.inputs.values[Input.MINIMUM_CASH][0]
    out = [
        "EBITDA first positive in: " + _first(years, lambda p: p[FLine.EBITDA] > 0),
        "Net income first positive in: " + _first(years, lambda p: p[FLine.NET_INCOME] > 0),
        "Free cash flow first positive in: " + _first(years, lambda p: p[FLine.FREE_CASH_FLOW] > 0),
        "Revenue grows faster than operating costs in: "
        + (
            ", ".join(
                p.label
                for prior, p in zip([f.actual, *years], years, strict=False)
                if p[FLine.REVENUE] * prior[FLine.OPERATING_COSTS]
                < prior[FLine.REVENUE] * p[FLine.OPERATING_COSTS]  # costs are negative
            )
            or "no year"
        ),
        "Minimum cash is a buffer the plan keeps by drawing funding (set by "
        f"{minimum.origin.value}); cash sitting at that level is the policy, not an outcome",
        "Funding is a modelling device that sizes the need; it is not committed. "
        + _funding_mix(f),
        "Cash falls below the minimum in: "
        + (funding.first_funding_period or "never within the forecast"),
        "Cash would run out without new funding in: "
        + (funding.cash_out_period or "never within the forecast"),
        "Operating costs are cash costs excluding cost of sales and depreciation; they are shown "
        "as positive amounts",
    ]
    if f.inputs.h1_revenue_share is not None:
        out.append("The budget follows last year's split of revenue between H1 and H2")
    return out


def _funding_mix(f: Forecast) -> str:
    shares = {v.value for v in f.inputs.values[Input.EQUITY_FUNDING_SHARE]}
    if shares == {Decimal(1)}:
        return "Shortfalls are funded with new equity (no interest)"
    if shares == {Decimal(0)}:
        return "Shortfalls are funded with debt (the funding facility, which carries interest)"
    return "Shortfalls are funded partly with new equity and partly with debt"


def _show(metric: Metric, currency: str | None) -> str:
    return format_value(metric.value, metric.unit, currency, metric.decimals)


def render_point(text: str, table: Mapping[str, Metric], currency: str | None) -> str:
    """Replace metric ids with their values; raises ``ValueError`` if the text breaks a rule."""
    unknown = [mid for mid in _PLACEHOLDER.findall(text) if mid not in table]
    if unknown:
        msg = f"unknown metric ids {', '.join(unknown)}"
        raise ValueError(msg)
    bare = _ALLOWED_DIGITS.sub("", _PLACEHOLDER.sub("", text))
    if re.search(r"\d", bare):
        msg = "types a number instead of a metric id"
        raise ValueError(msg)
    return _PLACEHOLDER.sub(lambda m: _show(table[m[1]], currency), text).strip()


def _review(
    answer: Commentary, table: Mapping[str, Metric], currency: str | None, limit: int
) -> tuple[list[str], list[str]]:
    points, errors = [], []
    for point in answer.points[:limit]:
        try:
            points.append(render_point(point.text, table, currency))
        except ValueError as exc:
            errors.append(f"{point.text[:80]!r}: {exc}")
    return points, errors


async def explain(llm: StructuredLLM, result: ForecastResult, config: ForecastConfig) -> None:
    """Add the model's commentary to ``result`` (in place)."""
    table = metrics(result)
    errors: list[str] = []
    for _attempt in range(1 + config.retries_on_invalid):
        answer = await llm.parse(
            model=config.model,
            system=prompts.COMMENTARY.format(max_points=config.max_points),
            content=[TextPart(_render(result, table, errors))],
            output_type=Commentary,
            max_tokens=config.max_tokens,
            effort=config.effort,
        )
        result.usage.append(answer.usage)
        result.commentary, errors = _review(
            answer.output, table, result.currency, config.max_points
        )
        if not errors:
            break
    result.rejected = errors


async def run_stage(
    llm: StructuredLLM | None,
    historicals: HistoricalsResult,
    drivers: Mapping[DriverKey, DriverInput],
    records: Sequence[FactRecord],
    *,
    overrides: Mapping[tuple[Input, str | None], Override] | None = None,
    config: ForecastConfig | None = None,
) -> ForecastResult:
    """Build the forecast; explain it when ``llm`` is given.

    The commentary is optional: if the model fails, the forecast stands and the failure is a
    note for the reviewer.
    """
    result = build(historicals, drivers, records, overrides=overrides)
    if llm is not None:
        try:
            await explain(llm, result, config or ForecastConfig())
        except Exception as exc:  # the numbers do not depend on the commentary
            result.notes.append(f"Commentary unavailable: {type(exc).__name__}: {exc}"[:300])
    return result


# --- Serialisation for storage, the API and the UI -------------------------------------------


def _amounts(period: ForecastPeriod) -> dict[str, str]:
    return {line.value: str(amount.quantize(CENT)) for line, amount in period.values.items()}


def _period(period: ForecastPeriod, kind: str) -> dict[str, Any]:
    return {
        "label": period.label,
        "kind": kind,
        "start": period.start.isoformat(),
        "end": period.end.isoformat(),
        "values": _amounts(period),
    }


def _kpis(columns: Sequence[ForecastPeriod]) -> dict[str, dict[str, str]]:
    out: dict[str, dict[str, str]] = {}
    for prior, period in zip([None, *columns], columns, strict=False):
        revenue = period[FLine.REVENUE]
        values = {
            "revenue_growth": None if prior is None else _ratio(revenue, prior[FLine.REVENUE]),
            "gross_margin": _ratio(period[FLine.GROSS_PROFIT], revenue),
            "ebitda_margin": _ratio(period[FLine.EBITDA], revenue),
            "net_margin": _ratio(period[FLine.NET_INCOME], revenue),
        }
        if values["revenue_growth"] is not None:
            values["revenue_growth"] -= 1
        out[period.label] = {
            k: str(v.quantize(Decimal("0.0001"))) for k, v in values.items() if v is not None
        }
    return out


def _driver_method(result: ForecastResult, key: Input) -> str | None:
    driver_key = DRIVER_INPUTS.get(key)
    driver = None if driver_key is None else result.drivers.get(driver_key)
    return None if driver is None else driver.method


def payload(result: ForecastResult) -> dict[str, Any]:
    f = result.forecast
    funding = f.funding

    def amount(value: Decimal | None) -> str | None:
        return None if value is None else str(value.quantize(CENT))

    return {
        "currency": result.currency,
        "line_order": [line.value for line in FLine],
        "statements": {line.value: STATEMENT_OF[line].value for line in FLine},
        "columns": [_period(f.actual, "actual"), *(_period(y, "forecast") for y in f.years)],
        "kpis": _kpis([f.actual, *f.years]),
        "budget": {
            "year": f.years[0].label,
            "months": [_period(m, "budget") for m in f.months],
            "h1_revenue_share": None if result.h1 is None else str(result.h1.share),
            "h1_source": None if result.h1 is None else result.h1.source,
        },
        "inputs": [
            {
                "key": key.value,
                "description": INPUT_SPECS[key].description,
                "unit": INPUT_SPECS[key].unit.value,
                "driver_method": _driver_method(result, key),
                "values": [
                    {
                        "year": year,
                        "value": str(v.value),
                        "origin": v.origin.value,
                        "note": v.note,
                        "override": None
                        if v.override is None
                        else {"reason": v.override.reason, "author": v.override.author},
                    }
                    for year, v in zip(f.inputs.years, f.inputs.values[key], strict=True)
                ],
            }
            for key in Input
        ],
        "funding": {
            "lowest_unfunded_cash": amount(funding.lowest_unfunded_cash),
            "lowest_unfunded_cash_period": funding.lowest_unfunded_cash_period,
            "peak_funding": amount(funding.peak_funding),
            "peak_funding_period": funding.peak_funding_period,
            "first_funding_period": funding.first_funding_period,
            "cash_out_period": funding.cash_out_period,
            "equity_raised": amount(funding.equity_raised),
            "peak_debt": amount(funding.peak_debt),
            "runway_months": None
            if funding.runway_months is None
            else str(funding.runway_months.quantize(Decimal("0.1"))),
        },
        "checks": [
            {
                "name": c.name,
                "passed": c.passed,
                "difference": str(c.difference.quantize(CENT)),
                "detail": c.detail,
            }
            for c in f.checks
        ],
        "issues": [
            {"severity": i.severity.value, "message": i.message, "period": None, "line": None}
            for i in f.issues
        ],
        "notes": result.notes,
        "commentary": result.commentary,
        "rejected_commentary": result.rejected,
    }


def stage_output(result: ForecastResult, records: Sequence[FactRecord]) -> StageOutput:
    by_id = {str(r.id): r for r in records}
    sources = [result.h1.source] if result.h1 else []
    sources += [s for t in targets(result.drivers).values() for s in t.sources]
    warnings = [i.message for i in result.forecast.issues if i.severity is not Severity.INFO]
    warnings += result.notes
    warnings += [f"Commentary point dropped: {e}" for e in result.rejected]
    return StageOutput(
        stage=StageName.FORECAST,
        payload={**payload(result), "sources": source_index(sources, by_id)},
        citations=citations(sources, by_id),
        warnings=list(dict.fromkeys(warnings)),
    )
