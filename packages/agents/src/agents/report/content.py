"""Read the approved plan and lay out the board deck, without any model call.

Every figure comes from the approved stage outputs as stored (historicals, drivers and
scenarios, whose base case is the approved forecast), so the deck says exactly what was
reviewed. Nothing is recomputed here except presentation ratios (growth, margins, CAGR).
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Any

from agents.forecast.stage import format_value
from agents.report.spec import (
    Chart,
    ChartKind,
    Deck,
    Layout,
    Row,
    Series,
    Slide,
    Table,
    Tile,
    Tone,
)
from fin_engine import Unit

D = Decimal
NONE = "\u2013"  # en dash: no value
ZERO = D(0)
THOUSAND = D(1000)
MILLION = D(1_000_000)
SCENARIO_ORDER = ("base", "upside", "downside")
MAX_RISKS = 4
# Inputs shown as key assumptions, in the order a board reads them.
KEY_INPUTS = (
    "revenue_growth",
    "gross_margin",
    "opex_growth",
    "investment_to_revenue",
    "debtor_days",
    "minimum_cash",
    "equity_funding_share",
)
_INPUT_LABELS = {
    "revenue_growth": "Revenue growth",
    "gross_margin": "Gross margin",
    "opex_growth": "Operating cost growth",
    "investment_to_revenue": "Investment / revenue",
    "da_to_fixed_assets": "D&A / fixed assets",
    "debtor_days": "Debtor days",
    "creditor_days": "Creditor days",
    "tax_rate": "Tax rate",
    "finance_costs": "Finance costs",
    "minimum_cash": "Minimum cash buffer",
    "funding_interest_rate": "Interest on debt funding",
    "equity_funding_share": "Share funded by equity",
    "debt_repayment": "Debt repaid a year",
}
_ORIGIN_LABELS = {
    "driver": "Approved driver",
    "override": "Changed in review",
    "default": "Policy default",
    "scenario": "Scenario adjustment",
    "ramp": "Climbs to management target",
}
# How an approved driver was set (fin_engine.Method values).
_METHOD_LABELS = {
    "historical": "From the accounts",
    "document": "Stated in documents",
    "judgement": "Analyst judgement",
    "override": "Changed in review",
}


class PlanError(ValueError):
    """The approved outputs do not contain what the report needs."""


@dataclass(frozen=True)
class ApprovedPlan:
    """The approved outputs the report is built from (stage payloads as stored)."""

    company: str
    historicals: Mapping[str, Any]
    assumptions: Mapping[str, Any]
    scenarios: Mapping[str, Any]
    prepared_on: date
    documents: Mapping[str, str] = field(default_factory=dict)  # document id → name


_DOCUMENT_LABELS = {
    "annual_report": "Annual report",
    "preliminary_results": "Preliminary results",
    "interim_results": "Half-year results",
    "admission_document": "Admission document",
    "trading_update": "Trading update",
    "agm_statement": "AGM statement",
    "capital_markets": "Fundraise announcement",
    "investor_presentation": "Investor presentation",
}
_FULL_YEAR = {"annual_report", "preliminary_results"}


def document_label(document_type: str | None, period_end: date | None, filename: str) -> str:
    """A name a board can read ("Half-year results Dec 2025"), not the uploaded file's name."""
    kind = _DOCUMENT_LABELS.get(document_type or "")
    if kind is None:
        return filename.rsplit(".", 1)[0]
    if period_end is None:
        return kind
    when = f"FY{period_end.year}" if document_type in _FULL_YEAR else f"{period_end:%b %Y}"
    return f"{kind} {when}"


# --- Reading the payloads --------------------------------------------------------------------


def _d(value: Any) -> Decimal | None:
    return None if value is None else D(str(value))


@dataclass(frozen=True)
class Column:
    """One year of the plan as the deck shows it."""

    label: str
    kind: str  # actual | budget | forecast
    revenue: Decimal | None
    growth: Decimal | None
    gross_margin: Decimal | None
    ebitda: Decimal | None
    ebitda_margin: Decimal | None
    net_income: Decimal | None
    free_cash_flow: Decimal | None
    cash: Decimal | None
    cash_before_funding: Decimal | None
    funding_raised: Decimal | None  # new equity and debt drawn in the year


@dataclass(frozen=True)
class Case:
    name: str
    label: str
    summary: Mapping[str, Any]
    forecast: Mapping[str, Any]
    adjustments: Sequence[Mapping[str, Any]]

    def amount(self, key: str) -> Decimal | None:
        return _d(self.summary.get(key))


def cases(plan: ApprovedPlan) -> dict[str, Case]:
    found = {
        s["name"]: Case(s["name"], s["label"], s["summary"], s["forecast"], s["adjustments"])
        for s in plan.scenarios.get("scenarios", [])
    }
    missing = [name for name in SCENARIO_ORDER if name not in found]
    if missing:
        msg = f"The approved scenarios lack {', '.join(missing)}"
        raise PlanError(msg)
    return found


def _ratio(num: Decimal | None, den: Decimal | None) -> Decimal | None:
    return None if num is None or not den else num / den


def forecast_columns(forecast: Mapping[str, Any]) -> list[Column]:
    """The actual year and the five forecast years of one case."""
    out = []
    kpis = forecast.get("kpis", {})
    for i, col in enumerate(forecast["columns"]):
        v = {k: D(x) for k, x in col["values"].items()}
        k = kpis.get(col["label"], {})
        funding = v.get("equity_raised", ZERO) + v.get("funding_drawn", ZERO)
        kind = col["kind"] if i != 1 else "budget"  # the first forecast year is budgeted monthly
        out.append(
            Column(
                label=col["label"],
                kind=kind,
                revenue=v.get("revenue"),
                growth=_d(k.get("revenue_growth")),
                gross_margin=_d(k.get("gross_margin")),
                ebitda=v.get("ebitda"),
                ebitda_margin=_d(k.get("ebitda_margin")),
                net_income=v.get("net_income"),
                free_cash_flow=v.get("free_cash_flow"),
                cash=v.get("cash"),
                cash_before_funding=v.get("cash_before_funding", v.get("cash")),
                funding_raised=None if col["kind"] == "actual" else funding,
            )
        )
    return out


def historical_columns(plan: ApprovedPlan, first_actual: str) -> list[Column]:
    """Complete historical years before the forecast's actual year (that one comes from it)."""
    out = []
    kpis = plan.historicals.get("kpis", {})
    for year in plan.historicals.get("years", []):
        if not year.get("complete") or year["label"] >= first_actual:
            continue
        lines = {x["line"]: D(x["amount"]) for x in year["lines"]}
        k = kpis.get(year["label"], {})
        out.append(
            Column(
                label=year["label"],
                kind="actual",
                revenue=lines.get("revenue"),
                growth=_d(k.get("revenue_growth")),
                gross_margin=_d(k.get("gross_margin")),
                ebitda=_d(k.get("ebitda")),
                ebitda_margin=_d(k.get("ebitda_margin")),
                net_income=lines.get("net_income"),
                free_cash_flow=_d(k.get("free_cash_flow")),
                cash=lines.get("cash"),
                cash_before_funding=lines.get("cash"),
                funding_raised=None,
            )
        )
    return out


def cagr(first: Decimal | None, last: Decimal | None, years: int) -> Decimal | None:
    if first is None or last is None or first <= 0 or last <= 0 or years <= 0:
        return None
    return D(float(last / first) ** (1 / years)) - 1


# --- Formatting ------------------------------------------------------------------------------


@dataclass(frozen=True)
class Scale:
    divisor: Decimal
    suffix: str  # "k" or "m"
    decimals: int


def table_scale(values: Sequence[Decimal | None]) -> Scale:
    largest = max((abs(v) for v in values if v is not None), default=ZERO)
    return Scale(MILLION, "m", 1) if largest >= 10 * MILLION else Scale(THOUSAND, "k", 0)


def symbol(currency: str | None) -> str:
    return {"EUR": "€", "GBP": "£", "USD": "$"}.get(currency or "", f"{currency or ''} ").strip()


def scaled(value: Decimal | None, scale: Scale) -> str:
    if value is None:
        return NONE
    shown = f"{abs(value) / scale.divisor:,.{scale.decimals}f}"
    if shown.strip("0.,") == "":
        return NONE if value == 0 else "0"
    return f"({shown})" if value < 0 else shown


def pct(value: Decimal | None) -> str:
    if value is None:
        return NONE
    shown = f"{abs(value) * 100:,.0f}%" if abs(value) >= 1 else f"{abs(value) * 100:.1f}%"
    return f"({shown})" if value < 0 else shown


def money(value: Decimal | None, currency: str | None) -> str:
    return NONE if value is None else format_value(value, Unit.AMOUNT, currency)


def input_value(value: Decimal, unit: str, currency: str | None) -> str:
    if unit == Unit.AMOUNT.value:
        return money(value, currency)
    return format_value(value, Unit(unit), currency)


# --- Slides ----------------------------------------------------------------------------------


@dataclass
class Figures:
    """What the narrative and the slides quote, computed once."""

    currency: str | None
    history: list[Column]
    base: list[Column]
    cases: dict[str, Case]

    @property
    def actual(self) -> Column:
        return self.base[0]

    @property
    def last(self) -> Column:
        return self.base[-1]

    @property
    def revenue_cagr(self) -> Decimal | None:
        return cagr(self.actual.revenue, self.last.revenue, len(self.base) - 1)

    def first_year(self, test: str) -> str | None:
        return self.cases["base"].summary.get(f"{test}_positive_in")


def figures(plan: ApprovedPlan) -> Figures:
    found = cases(plan)
    base = forecast_columns(found["base"].forecast)
    history = historical_columns(plan, base[0].label)
    currency = plan.scenarios.get("currency") or plan.historicals.get("currency")
    return Figures(currency, history, base, found)


def _runway_text(case: Case) -> str:
    months = case.amount("runway_months")
    out = case.summary.get("cash_out_period")
    if out is None:
        return "Cash lasts the plan"
    if months is None:
        return f"Cash runs out in {out}"
    return f"{months:.1f} months (to {out})"


def summary_tiles(f: Figures) -> list[Tile]:
    base = f.cases["base"]
    growth = f.revenue_cagr
    ebitda_in = f.first_year("ebitda")
    return [
        Tile(
            label=f"Revenue {f.last.label}",
            value=money(f.last.revenue, f.currency),
            note=f"from {money(f.actual.revenue, f.currency)} in {f.actual.label}"
            + (f", {pct(growth)} a year" if growth is not None else ""),
            tone=Tone.GOOD if growth and growth > 0 else Tone.NEUTRAL,
        ),
        Tile(
            label=f"EBITDA {f.last.label}",
            value=money(f.last.ebitda, f.currency),
            note=f"positive from {ebitda_in}"
            if ebitda_in
            else (margin_trend(f) or "negative throughout the plan"),
            tone=Tone.GOOD if ebitda_in else Tone.BAD,
        ),
        Tile(
            label="Funding need (base case)",
            value=money(base.amount("peak_funding"), f.currency),
            note=_funding_timing(base),
            tone=Tone.BAD if (base.amount("peak_funding") or ZERO) > 0 else Tone.GOOD,
        ),
        Tile(
            label="Cash runway without funding",
            value=_runway_value(base),
            note=f"from the end of {f.actual.label}",
            tone=Tone.BAD if base.summary.get("cash_out_period") else Tone.GOOD,
        ),
    ]


def _funding_timing(case: Case) -> str:
    first = case.summary.get("first_funding_period")
    if not first:
        return "no new funding needed"
    return f"first needed {first}, peak {case.summary.get('peak_funding_period')}"


def _runway_value(case: Case) -> str:
    months = case.amount("runway_months")
    if case.summary.get("cash_out_period") is None:
        return "Full plan"
    return f"{months:.1f} months" if months is not None else NONE


def _chart_number_format(scale: Scale) -> str:
    return "#,##0.0" if scale.decimals else "#,##0"


def chart_scale(values: Sequence[Decimal | None]) -> Scale:
    """Millions with one decimal from a million up: short axis labels a board reads at once."""
    largest = max((abs(v) for v in values if v is not None), default=ZERO)
    return Scale(MILLION, "m", 1) if largest >= MILLION else Scale(THOUSAND, "k", 0)


def plan_chart(f: Figures) -> Chart:
    columns = [*f.history, *f.base]
    scale = chart_scale([c.revenue for c in columns] + [c.ebitda for c in columns])

    def values(attr: str) -> list[float | None]:
        out: list[float | None] = []
        for c in columns:
            v = getattr(c, attr)
            out.append(None if v is None else float(v / scale.divisor))
        return out

    return Chart(
        kind=ChartKind.COLUMNS,
        title=f"Revenue and EBITDA ({symbol(f.currency)}{scale.suffix})",
        categories=[c.label for c in columns],
        series=[
            Series(name="Revenue", values=values("revenue")),
            Series(name="EBITDA", values=values("ebitda")),
        ],
        number_format=_chart_number_format(scale),
    )


def cumulative_funding(columns: Sequence[Column]) -> list[Decimal]:
    """New funding raised from the start of the plan to the end of each year."""
    total, out = ZERO, []
    for col in columns:
        total += col.funding_raised or ZERO
        out.append(total)
    return out


def scenario_chart(f: Figures) -> Chart:
    """Funding each case has needed so far; its last point is the case's funding need."""
    ordered = [f.cases[n] for n in SCENARIO_ORDER]
    per_case = {c.name: cumulative_funding(forecast_columns(c.forecast)) for c in ordered}
    scale = chart_scale([v for values in per_case.values() for v in values])
    return Chart(
        kind=ChartKind.LINES,
        title=f"New funding needed to date ({symbol(f.currency)}{scale.suffix})",
        categories=[col.label for col in f.base],
        series=[
            Series(name=c.label, values=[float(v / scale.divisor) for v in per_case[c.name]])
            for c in ordered
        ],
        number_format=_chart_number_format(scale),
    )


def citation(plan: ApprovedPlan, fact_ids: Sequence[str]) -> str:
    index = plan.assumptions.get("sources", {})
    for fact_id in fact_ids:
        source = index.get(fact_id)
        if source is None:
            continue
        name = plan.documents.get(str(source.get("document_id")), "Company documents")
        name = name.removesuffix(".pdf")
        page = source.get("page")
        return f"{name}, p. {page}" if page else name
    return ""


def _shorten(text: str, limit: int = 95) -> str:
    text = " ".join(text.split()).rstrip(".")
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "\u2026"


def _inputs(case: Case) -> dict[str, Mapping[str, Any]]:
    return {i["key"]: i for i in case.forecast.get("inputs", [])}


def describe_values(spec: Mapping[str, Any], currency: str | None) -> str:
    """One value, or where it starts and ends when it changes over the plan."""
    values = [D(v["value"]) for v in spec["values"]]
    first = input_value(values[0], spec["unit"], currency)
    if len(set(values)) == 1:
        return first
    return f"{first} \u2192 {input_value(values[-1], spec['unit'], currency)}"


def why(
    plan: ApprovedPlan, spec: Mapping[str, Any], driver: Mapping[str, Any] | None
) -> tuple[str, Sequence[str]]:
    """Why the base case uses this value, in a few words, and the facts that support it."""
    first = spec["values"][0]
    origin = first["origin"]
    sources: Sequence[str] = driver["sources"] if driver else ()
    target = driver.get("target") if driver else None
    if origin == "override":
        reason = (first.get("override") or {}).get("reason") or "no reason given"
        return f"Changed in review: {reason}", ()
    if origin == "ramp" and target is not None:
        level = input_value(D(target["value"]), spec["unit"], plan.scenarios.get("currency"))
        return f"Climbs to the management target of {level} by {target['year']}", target["sources"]
    if origin == "default" or driver is None:
        note = str(first.get("note") or "Policy default").removeprefix("Policy: ")
        note = note.split("; set ", 1)[0]  # drop how-to-change hints meant for the app
        return note[:1].upper() + note[1:], ()
    method = driver.get("method")
    if method == "historical":
        basis = driver.get("basis") or []
        return (f"Keeps the {basis[-1]} actual" if basis else "From the accounts"), sources
    if method == "override":
        reason = (driver.get("override") or {}).get("reason") or "no reason given"
        return f"Changed in review: {reason}", sources
    prefix = "Analyst judgement" if method == "judgement" else "From the documents"
    rationale = str(driver.get("rationale") or "")
    return (f"{prefix}: {rationale}" if rationale else prefix), sources


def assumptions_table(plan: ApprovedPlan, f: Figures) -> Table:
    """The key assumptions of the base case: value, why, and where it comes from."""
    base_inputs = _inputs(f.cases["base"])
    drivers = {d["key"]: d for d in plan.assumptions.get("drivers", [])}
    rows = []
    for key in KEY_INPUTS:
        spec = base_inputs.get(key)
        if spec is None or not spec["values"]:
            continue
        reason, sources = why(plan, spec, drivers.get(key))
        cited = citation(plan, sources) if sources else ""
        rows.append(
            Row(
                label=_INPUT_LABELS.get(key, key),
                cells=[describe_values(spec, f.currency), _shorten(reason), cited or NONE],
            )
        )
    return Table(
        columns=["Assumption", "Base case", "Why", "Source"],
        rows=rows,
        column_weights=[2.3, 1.9, 5.2, 3],
    )


def scenario_table(f: Figures) -> Table:
    """What each case assumes differently, then what it leads to."""
    ordered = [f.cases[n] for n in SCENARIO_ORDER]
    inputs = [_inputs(c) for c in ordered]
    adjusted = [a["input"] for c in ordered for a in c.adjustments]
    changed = [
        key
        for key in inputs[0]
        if any(
            [v["value"] for v in other[key]["values"]]
            != [v["value"] for v in inputs[0][key]["values"]]
            for other in inputs[1:]
            if key in other
        )
    ]
    keys = list(dict.fromkeys([*adjusted, *changed]))
    rows = [
        Row(
            label=_INPUT_LABELS.get(key, key),
            cells=[
                describe_values(case_inputs[key], f.currency) if key in case_inputs else NONE
                for case_inputs in inputs
            ],
        )
        for key in keys
        if key in inputs[0]
    ]
    last = f.last.label
    rows += [
        Row(label=f"Outcome in {last}", cells=["", "", ""], bold=True),
        Row(label="Revenue", cells=[money(c.amount("revenue"), f.currency) for c in ordered]),
        Row(label="EBITDA", cells=[money(c.amount("ebitda"), f.currency) for c in ordered]),
        Row(
            label="EBITDA positive from",
            cells=[c.summary.get("ebitda_positive_in") or "Not in plan" for c in ordered],
        ),
        Row(
            label="Funding need",
            cells=[money(c.amount("peak_funding"), f.currency) for c in ordered],
            bold=True,
        ),
    ]
    return Table(
        columns=["", *(c.label for c in ordered)],
        rows=rows,
        column_weights=[2.6, 2.1, 2.1, 2.1],
        right_aligned=True,
    )


def funding_tiles(f: Figures) -> list[Tile]:
    base, down, up = (f.cases[n] for n in ("base", "downside", "upside"))
    equity = base.amount("equity_raised") or ZERO
    debt = base.amount("peak_debt") or ZERO
    mix = (
        "all new equity"
        if equity and not debt
        else "all debt"
        if debt and not equity
        else "equity and debt"
        if equity and debt
        else "none required"
    )
    return [
        Tile(
            label="Cash runs out",
            value=base.summary.get("cash_out_period") or "Not in plan",
            note=_runway_text(base),
            tone=Tone.BAD if base.summary.get("cash_out_period") else Tone.GOOD,
        ),
        Tile(
            label="Base funding need",
            value=money(base.amount("peak_funding"), f.currency),
            note=f"{mix}; {_funding_timing(base)}",
            tone=Tone.NEUTRAL,
        ),
        Tile(
            label="Downside funding need",
            value=money(down.amount("peak_funding"), f.currency),
            note=f"upside: {money(up.amount('peak_funding'), f.currency)}",
            tone=Tone.BAD,
        ),
    ]


# --- Code-written bullets (used when no model commentary is available) ----------------------


def code_summary(f: Figures) -> list[str]:
    out = []
    growth = f.revenue_cagr
    out.append(
        f"Revenue grows from {money(f.actual.revenue, f.currency)} in {f.actual.label} to "
        f"{money(f.last.revenue, f.currency)} in {f.last.label}"
        + (f" ({pct(growth)} a year)." if growth is not None else ".")
    )
    ebitda_in = f.first_year("ebitda")
    trend = margin_trend(f)
    if ebitda_in:
        out.append(f"EBITDA turns positive in {ebitda_in}.")
    else:
        out.append(
            f"EBITDA stays negative through {f.last.label}" + (f"; {trend}." if trend else ".")
        )
    # Funding is the headline and the funding slide's message; not repeated here.
    return out


def code_funding(f: Figures) -> list[str]:
    base = f.cases["base"]
    if not base.summary.get("first_funding_period"):
        return ["No new funding is needed in the base case."]
    out = base.summary.get("cash_out_period")
    return [
        f"The base case needs {money(base.amount('peak_funding'), f.currency)} of new funding "
        f"from {base.summary['first_funding_period']}"
        + (f"; without it, cash runs out in {out}." if out else ".")
    ]


def cited_risk(plan: ApprovedPlan, risk: Mapping[str, Any]) -> str:
    """A risk from the documents with the page it comes from."""
    text = str(risk["text"]).strip().rstrip(".")
    cited = citation(plan, risk.get("sources", []))
    return f"{text} ({cited})." if cited else f"{text}."


SHORT_RUNWAY_MONTHS = 12


def plan_risks(f: Figures) -> list[str]:
    """Risks the figures themselves show, for when the documents record too few."""
    base, down = f.cases["base"], f.cases["downside"]
    out: list[str] = []
    months = base.amount("runway_months")
    if months is not None and months < SHORT_RUNWAY_MONTHS:
        out.append(
            f"Cash lasts {months:.1f} months without new funding: the raise has to close "
            f"by {base.summary.get('cash_out_period')}."
        )
    if not any(c.summary.get("ebitda_positive_in") for c in f.cases.values()):
        out.append("EBITDA stays negative in every case, so the plan relies on outside funding.")
    gap = (down.amount("peak_funding") or ZERO) - (base.amount("peak_funding") or ZERO)
    if gap > 0:
        out.append(
            f"In the downside case the funding need is {money(gap, f.currency)} higher "
            "than in the base case."
        )
    return out


def code_risks(plan: ApprovedPlan, f: Figures) -> list[str]:
    out = [cited_risk(plan, r) for r in plan.assumptions.get("risks", [])[:MAX_RISKS]]
    judgement = [
        _INPUT_LABELS.get(d["key"], d["key"]).lower()
        for d in plan.assumptions.get("drivers", [])
        if d.get("method") == "judgement"
    ]
    if judgement:
        out.append(f"Set by analyst judgement, not by the documents: {', '.join(judgement)}.")
    out += plan_risks(f)
    return out[:MAX_RISKS] or ["No risks were recorded with the approved drivers."]


# --- The deck --------------------------------------------------------------------------------


@dataclass(frozen=True)
class Narrative:
    headline: str
    summary: list[str]
    funding: list[str]
    risks: list[str]


def code_narrative(plan: ApprovedPlan, f: Figures) -> Narrative:
    base = f.cases["base"]
    need = base.amount("peak_funding") or ZERO
    headline = (
        f"The plan needs {money(need, f.currency)} of new funding, first from "
        f"{base.summary.get('first_funding_period')}"
        if need > 0
        else "The plan is funded from existing cash"
    )
    return Narrative(headline, code_summary(f), code_funding(f), code_risks(plan, f))


def cases_note(f: Figures) -> str:
    adjusted = any(f.cases[n].adjustments for n in ("upside", "downside"))
    note = (
        "Each case moves only the assumptions listed; everything else is the base case"
        if adjusted
        else "Upside and downside differ from the base case only by overrides made in review"
    )
    return f"{note}. Arrows show the first and last forecast year."


def margin_trend(f: Figures) -> str:
    """How the EBITDA margin moves over the plan, in words (empty if it cannot be told)."""
    first, last = f.actual.ebitda_margin, f.last.ebitda_margin
    if first is None or last is None:
        return ""
    if first < 0 and last < 0:
        verb = "fall" if last > first else "grow"
        return f"losses {verb} from {pct(-first)} to {pct(-last)} of revenue"
    return f"EBITDA margin moves from {pct(first)} to {pct(last)}"


def _assumptions_takeaway(plan: ApprovedPlan, f: Figures) -> str:
    inputs = _inputs(f.cases["base"])
    parts = []
    if "revenue_growth" in inputs:
        parts.append(f"revenue growth of {describe_values(inputs['revenue_growth'], f.currency)}")
    if "opex_growth" in inputs:
        parts.append(
            f"operating costs growing {describe_values(inputs['opex_growth'], f.currency)} a year"
        )
    if not parts:
        return "The base case runs on the approved drivers below."
    return f"The base case rests on {' and '.join(parts)}."


def _plan_takeaway(f: Figures) -> str:
    growth = f.revenue_cagr
    ebitda_in = f.first_year("ebitda")
    grows = f"Revenue grows {pct(growth)} a year" if growth is not None else "Revenue changes"
    if ebitda_in:
        then = f"EBITDA turns positive in {ebitda_in}"
    else:
        then = margin_trend(f) or "EBITDA stays negative"
    return f"{grows} to {f.last.label}; {then}."


def _scenario_takeaway(f: Figures) -> str:
    up, down = f.cases["upside"], f.cases["downside"]
    out = (
        f"Funding need ranges from {money(up.amount('peak_funding'), f.currency)} (upside) to "
        f"{money(down.amount('peak_funding'), f.currency)} (downside)"
    )
    turns = up.summary.get("ebitda_positive_in")
    if turns and turns != f.first_year("ebitda"):
        out += f"; only the upside turns EBITDA positive, in {turns}"
    return out + "."


def _checks_note(plan: ApprovedPlan) -> str:
    checks = list(plan.scenarios.get("checks", []))
    failed = sum(not c.get("passed", True) for c in checks)
    if failed:
        return f"{failed} of {len(checks)} scenario checks failed and were accepted in review."
    return "Balance sheet, cash and budget checks pass in every case."


def build_deck(plan: ApprovedPlan, f: Figures, narrative: Narrative) -> Deck:
    return Deck(
        company=plan.company,
        title=f"{plan.company}: five-year plan and funding",
        subtitle=f"Board report · {plan.prepared_on:%d %B %Y} · figures in "
        f"{f.currency or 'reported currency'}",
        currency=f.currency,
        prepared_on=plan.prepared_on,
        slides=[
            Slide(
                title=f"{plan.company}: five-year plan and funding",
                takeaway=narrative.headline,
                tiles=summary_tiles(f),
                chart=plan_chart(f),
                bullets=narrative.summary,
                bullets_title="Summary",
                footnote="Figures are computed by code from the approved plan. "
                + _checks_note(plan),
            ),
            Slide(
                title="Key assumptions",
                takeaway=_assumptions_takeaway(plan, f),
                table=assumptions_table(plan, f),
                footnote="Base case. Arrows show the first and last forecast year. Sources are "
                "pages of the uploaded documents.",
            ),
            Slide(
                title="Differences between scenarios",
                takeaway=_scenario_takeaway(f),
                table=scenario_table(f),
                chart=scenario_chart(f),
                layout=Layout.SIDE_BY_SIDE,
                footnote=cases_note(f),
            ),
            Slide(
                title="Risks and funding",
                takeaway=narrative.funding[0] if narrative.funding else _funding_takeaway(f),
                tiles=funding_tiles(f),
                bullets=narrative.risks[:MAX_RISKS],
                bullets_title="Risks",
                footnote="Funding is sized by the model to keep the cash buffer; it is not "
                "committed.",
            ),
        ],
    )


def _funding_takeaway(f: Figures) -> str:
    base = f.cases["base"]
    if not base.summary.get("first_funding_period"):
        return "No new funding is needed in the base case."
    out = base.summary.get("cash_out_period")
    return (
        f"The base case needs {money(base.amount('peak_funding'), f.currency)} from "
        f"{base.summary['first_funding_period']}"
        + (f"; without it, cash runs out in {out}." if out else ".")
    )
