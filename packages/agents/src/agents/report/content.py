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
            note=f"positive from {ebitda_in}" if ebitda_in else "negative throughout the plan",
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


_KIND_MARK = {"actual": "A", "budget": "B", "forecast": "F"}


def _column_header(col: Column) -> str:
    return f"{col.label} {_KIND_MARK[col.kind]}"


def plan_table(f: Figures) -> Table:
    columns = [*f.history, *f.base]
    scale = table_scale([c.revenue for c in columns] + [c.cash for c in columns])
    amount_rows = (
        ("Revenue", "revenue", True),
        ("EBITDA", "ebitda", True),
        ("Net income", "net_income", False),
        ("Free cash flow", "free_cash_flow", False),
        ("Closing cash", "cash", False),
        ("Funding raised in year", "funding_raised", False),
    )
    ratio_rows = (
        ("Revenue growth", "growth", 1),
        ("Gross margin", "gross_margin", 2),
        ("EBITDA margin", "ebitda_margin", 3),
    )
    rows = [
        Row(label=label, cells=[scaled(getattr(c, attr), scale) for c in columns], bold=bold)
        for label, attr, bold in amount_rows
    ]
    for label, attr, position in ratio_rows:
        rows.insert(position, Row(label=label, cells=[pct(getattr(c, attr)) for c in columns]))
    budget = f.base[1].label if len(f.base) > 1 else ""
    return Table(
        columns=[f"{symbol(f.currency)}{scale.suffix}", *(_column_header(c) for c in columns)],
        rows=rows,
        first_forecast_column=1 + len(f.history) + 1,
        unit_note=(
            f"{symbol(f.currency)}{scale.suffix}; A actual, B budget ({budget} is planned month "
            "by month), F forecast; negatives in brackets"
        ),
    )


def _chart_number_format(scale: Scale) -> str:
    return "#,##0.0" if scale.decimals else "#,##0"


def plan_chart(f: Figures) -> Chart:
    columns = [*f.history, *f.base]
    scale = table_scale([c.revenue for c in columns])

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


def funding_chart(f: Figures) -> Chart:
    """Revenue against the new funding each base-case year needs."""
    scale = table_scale([c.revenue for c in f.base] + [c.funding_raised for c in f.base])

    def values(attr: str) -> list[float | None]:
        return [
            None if getattr(c, attr) is None else float(getattr(c, attr) / scale.divisor)
            for c in f.base
        ]

    return Chart(
        kind=ChartKind.COLUMNS,
        title=f"Revenue and new funding, base case ({symbol(f.currency)}{scale.suffix})",
        categories=[c.label for c in f.base],
        series=[
            Series(name="Revenue", values=values("revenue")),
            Series(name="New funding in year", values=values("funding_raised")),
        ],
        number_format=_chart_number_format(scale),
    )


def scenario_table(f: Figures) -> Table:
    ordered = [f.cases[n] for n in SCENARIO_ORDER]
    scale = table_scale(
        [c.amount("peak_funding") for c in ordered] + [c.amount("revenue") for c in ordered]
    )
    last = f.last.label

    def row(label: str, cells: list[str], *, bold: bool = False) -> Row:
        return Row(label=label, cells=cells, bold=bold)

    return Table(
        columns=[f"{symbol(f.currency)}{scale.suffix}", *(c.label for c in ordered)],
        rows=[
            row(f"Revenue {last}", [scaled(c.amount("revenue"), scale) for c in ordered]),
            row(f"EBITDA {last}", [scaled(c.amount("ebitda"), scale) for c in ordered]),
            row(f"EBITDA margin {last}", [pct(c.amount("ebitda_margin")) for c in ordered]),
            row(
                "EBITDA positive from",
                [c.summary.get("ebitda_positive_in") or "Not in plan" for c in ordered],
            ),
            row(
                "Funding need (peak)",
                [scaled(c.amount("peak_funding"), scale) for c in ordered],
                bold=True,
            ),
            row(
                "Cash runs out without funding",
                [c.summary.get("cash_out_period") or "Not in plan" for c in ordered],
            ),
            row(f"Closing cash {last}", [scaled(c.amount("closing_cash"), scale) for c in ordered]),
        ],
        unit_note=f"{symbol(f.currency)}{scale.suffix}; negatives in brackets",
    )


def scenario_chart(f: Figures) -> Chart:
    ordered = [f.cases[n] for n in SCENARIO_ORDER]
    per_case = {c.name: forecast_columns(c.forecast) for c in ordered}
    scale = table_scale([col.cash_before_funding for cols in per_case.values() for col in cols])
    return Chart(
        kind=ChartKind.LINES,
        title=f"Cash before new funding ({symbol(f.currency)}{scale.suffix})",
        categories=[col.label for col in per_case["base"]],
        series=[
            Series(
                name=c.label,
                values=[
                    None
                    if col.cash_before_funding is None
                    else float(col.cash_before_funding / scale.divisor)
                    for col in per_case[c.name]
                ],
            )
            for c in ordered
        ],
        number_format=_chart_number_format(scale),
        unit_note="Below zero is the cumulative funding the case needs",
    )


def _citation(plan: ApprovedPlan, fact_ids: Sequence[str]) -> str:
    index = plan.assumptions.get("sources", {})
    for fact_id in fact_ids:
        source = index.get(fact_id)
        if source is None:
            continue
        name = plan.documents.get(str(source.get("document_id")), "Company documents")
        page = source.get("page")
        return f"{name}, p. {page}" if page else name
    return ""


def assumptions_table(plan: ApprovedPlan, f: Figures) -> Table:
    base_inputs = {i["key"]: i for i in f.cases["base"].forecast.get("inputs", [])}
    drivers = {d["key"]: d for d in plan.assumptions.get("drivers", [])}
    rows = []
    for key in KEY_INPUTS:
        spec = base_inputs.get(key)
        if spec is None or not spec["values"]:
            continue
        values = {D(v["value"]) for v in spec["values"]}
        first = spec["values"][0]
        shown = input_value(D(first["value"]), spec["unit"], f.currency)
        driver = drivers.get(key)
        target: dict[str, Any] | None = driver.get("target") if driver else None
        sources: list[str] = driver["sources"] if driver else []
        if first["origin"] == "ramp" and target is not None:
            level = input_value(D(target["value"]), spec["unit"], f.currency)
            shown += f" rising to {level} by {target['year']}"
            sources = target["sources"]
        elif len(values) > 1:
            shown += " (varies by year)"
        origin = _ORIGIN_LABELS.get(first["origin"], first["origin"])
        if first["origin"] == "driver" and driver is not None:
            origin = _METHOD_LABELS.get(driver["method"], origin)
        cited = _citation(plan, sources) if sources else ""
        rows.append(Row(label=_INPUT_LABELS.get(key, key), cells=[shown, origin, cited or NONE]))
    return Table(
        columns=["Assumption (base case)", "Value", "Set by", "Source"],
        rows=rows,
        column_weights=[3, 2, 3, 4],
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
    base = f.cases["base"]
    out = []
    growth = f.revenue_cagr
    out.append(
        f"Revenue grows from {money(f.actual.revenue, f.currency)} in {f.actual.label} to "
        f"{money(f.last.revenue, f.currency)} in {f.last.label}"
        + (f" ({pct(growth)} a year)." if growth is not None else ".")
    )
    ebitda_in = f.first_year("ebitda")
    out.append(
        f"EBITDA turns positive in {ebitda_in}."
        if ebitda_in
        else f"EBITDA stays negative through {f.last.label} "
        f"({money(f.last.ebitda, f.currency)} in the last year)."
    )
    if base.summary.get("first_funding_period"):
        out.append(
            f"Cash falls below the buffer in {base.summary['first_funding_period']}; the base case "
            f"needs {money(base.amount('peak_funding'), f.currency)} of funding by "
            f"{base.summary.get('peak_funding_period')}."
        )
    else:
        out.append("The base case needs no new funding over the plan.")
    return out


def code_funding(f: Figures) -> list[str]:
    base, up, down = (f.cases[n] for n in SCENARIO_ORDER)
    if not base.summary.get("first_funding_period"):
        return ["No raise is needed in the base case; the downside shows the buffer to keep."]
    return [
        f"The base case needs {money(base.amount('peak_funding'), f.currency)}, first drawn in "
        f"{base.summary['first_funding_period']} and peaking in "
        f"{base.summary.get('peak_funding_period')}.",
        f"The downside needs {money(down.amount('peak_funding'), f.currency)}; the upside "
        f"{money(up.amount('peak_funding'), f.currency)}.",
    ]


def code_risks(plan: ApprovedPlan) -> list[str]:
    out = [r["text"] for r in plan.assumptions.get("risks", [])[:2]]
    judgement = [
        _INPUT_LABELS.get(d["key"], d["key"]).lower()
        for d in plan.assumptions.get("drivers", [])
        if d.get("method") == "judgement"
    ]
    if judgement:
        out.append(f"Set by judgement, not by the documents: {', '.join(judgement)}.")
    return out or ["No risks were recorded with the approved drivers."]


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
    return Narrative(headline, code_summary(f), code_funding(f), code_risks(plan))


def _first_points(points: Sequence[str], fallback: Sequence[str], limit: int = 3) -> list[str]:
    return list(points[:limit]) if points else list(fallback[:limit])


def code_drivers(f: Figures) -> list[str]:
    """What the base forecast runs on, when the approved forecast has no commentary."""
    inputs = {i["key"]: i for i in f.cases["base"].forecast.get("inputs", [])}

    def first(key: str) -> Decimal | None:
        spec = inputs.get(key)
        return D(spec["values"][0]["value"]) if spec and spec["values"] else None

    out = []
    growth, opex = first("revenue_growth"), first("opex_growth")
    if growth is not None and opex is not None:
        out.append(
            f"Revenue grows {pct(growth)} a year and operating costs {pct(opex)} a year in "
            f"{f.base[1].label if len(f.base) > 1 else 'the first year'}."
        )
    if (margin := first("gross_margin")) is not None:
        out.append(f"Gross margin is held at {pct(margin)}.")
    if (invest := first("investment_to_revenue")) is not None:
        out.append(f"Investment runs at {pct(invest)} of revenue.")
    return out


def code_cases(f: Figures) -> list[str]:
    """One line per case on how it moves the base drivers."""
    out = []
    for name in ("upside", "downside"):
        case = f.cases[name]
        notes = [a["note"].split(": ", 1)[-1] for a in case.adjustments]
        if notes:
            out.append(f"{case.label}: {'; '.join(notes)}.")
    return out


def _plan_takeaway(f: Figures) -> str:
    growth = f.revenue_cagr
    ebitda_in = f.first_year("ebitda")
    grows = f"Revenue grows {pct(growth)} a year" if growth is not None else "Revenue changes"
    turns = f"EBITDA turns positive in {ebitda_in}" if ebitda_in else "EBITDA stays negative"
    return f"{grows} to {f.last.label}; {turns}."


def _scenario_takeaway(f: Figures) -> str:
    up, down = f.cases["upside"], f.cases["downside"]
    return (
        f"Funding need ranges from {money(up.amount('peak_funding'), f.currency)} (upside) to "
        f"{money(down.amount('peak_funding'), f.currency)} (downside)."
    )


def _checks_note(plan: ApprovedPlan) -> str:
    checks = list(plan.scenarios.get("checks", []))
    failed = sum(not c.get("passed", True) for c in checks)
    if failed:
        return f"{failed} of {len(checks)} scenario checks failed and were accepted in review."
    return "Balance sheet, cash and budget checks pass in every case."


def build_deck(plan: ApprovedPlan, f: Figures, narrative: Narrative) -> Deck:
    base_commentary = f.cases["base"].forecast.get("commentary", [])
    scenario_commentary = plan.scenarios.get("commentary", [])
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
                chart=funding_chart(f),
                bullets=narrative.summary,
                bullets_title="Summary",
                footnote="Figures are computed by code from the approved plan. "
                + _checks_note(plan),
            ),
            Slide(
                title="Historicals and five-year forecast",
                takeaway=_plan_takeaway(f),
                table=plan_table(f),
                chart=plan_chart(f),
                bullets=_first_points(base_commentary, code_drivers(f)),
                bullets_title="What drives the forecast",
            ),
            Slide(
                title="Scenarios",
                takeaway=_scenario_takeaway(f),
                table=scenario_table(f),
                chart=scenario_chart(f),
                bullets=_first_points(scenario_commentary, code_cases(f)),
                bullets_title="How the cases differ",
                footnote="Upside and downside move the base drivers by fixed steps, "
                "then apply any overrides made in review.",
            ),
            Slide(
                title="Runway and funding",
                takeaway=_funding_takeaway(f),
                tiles=funding_tiles(f),
                table=assumptions_table(plan, f),
                bullets=[*narrative.funding, *narrative.risks],
                bullets_title="Funding plan and risks",
                footnote="Funding is sized by the model to keep the cash buffer; it is not "
                "committed. Sources are pages of the uploaded documents.",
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
