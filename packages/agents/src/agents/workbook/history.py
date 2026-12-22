"""The Historicals sheet: the reviewed statements, with each figure's page.

A subtotal is a formula when its parts add up to it. When a document's own rounding makes them
differ, the printed subtotal is kept as a number so the sheet says what the document says.
"""

from collections.abc import Mapping, Sequence
from decimal import Decimal
from typing import Any

from agents.workbook.expr import Cell, Expr, divide, expr, total
from agents.workbook.expr import Range as Cells
from agents.workbook.sheet import (
    ASIDE,
    PLAIN,
    SLATE,
    SUBTOTAL,
    Book,
    Ink,
    Look,
    Sheet,
)
from agents.workbook.source import ModelSource, label
from fin_engine import Line

D = Decimal
NAME = "Historicals"
SECTIONS = (
    ("income_statement", "Income statement"),
    ("balance_sheet", "Balance sheet"),
    ("cash_flow", "Cash flow"),
    ("operating", "Operating figures"),
)
PARTS: dict[Line, tuple[Line, ...]] = {
    Line.GROSS_PROFIT: (Line.REVENUE, Line.COST_OF_SALES),
    Line.OPERATING_PROFIT: (
        Line.GROSS_PROFIT,
        Line.OTHER_OPERATING_INCOME,
        Line.DISTRIBUTION_COSTS,
        Line.ADMINISTRATIVE_EXPENSES,
        Line.EXCEPTIONAL_ITEMS,
        Line.OTHER_OPERATING_ITEMS,
    ),
    Line.PROFIT_BEFORE_TAX: (
        Line.OPERATING_PROFIT,
        Line.FINANCE_INCOME,
        Line.FINANCE_COSTS,
        Line.OTHER_FINANCE_ITEMS,
    ),
    Line.NET_INCOME: (Line.PROFIT_BEFORE_TAX, Line.TAX),
    Line.TOTAL_ASSETS: (
        Line.INTANGIBLE_ASSETS,
        Line.PROPERTY_PLANT_EQUIPMENT,
        Line.INVESTMENTS,
        Line.INVENTORIES,
        Line.TRADE_RECEIVABLES,
        Line.OTHER_RECEIVABLES,
        Line.CASH,
        Line.OTHER_ASSETS,
    ),
    Line.TOTAL_LIABILITIES: (
        Line.TRADE_PAYABLES,
        Line.OTHER_PAYABLES,
        Line.BORROWINGS_CURRENT,
        Line.BORROWINGS_NON_CURRENT,
        Line.LEASE_LIABILITIES,
        Line.DEFERRED_INCOME,
        Line.DEFERRED_CONSIDERATION,
        Line.OTHER_LIABILITIES,
    ),
    Line.TOTAL_EQUITY: (
        Line.SHARE_CAPITAL,
        Line.SHARE_PREMIUM,
        Line.RETAINED_EARNINGS,
        Line.OTHER_RESERVES,
        Line.OTHER_EQUITY,
    ),
    Line.CASH_FROM_INVESTING: (Line.CAPEX, Line.CAPITALISED_DEVELOPMENT, Line.OTHER_INVESTING),
    Line.CASH_FROM_FINANCING: (
        Line.PROCEEDS_SHARE_ISSUE,
        Line.PROCEEDS_BORROWINGS,
        Line.REPAYMENT_BORROWINGS,
        Line.OTHER_FINANCING,
    ),
    Line.NET_CHANGE_IN_CASH: (
        Line.CASH_FROM_OPERATIONS,
        Line.CASH_FROM_INVESTING,
        Line.CASH_FROM_FINANCING,
    ),
    Line.CLOSING_CASH: (Line.OPENING_CASH, Line.NET_CHANGE_IN_CASH),
}
History = Mapping[tuple[str, Line], Cell]  # (year, line) → its cell
_ORIGIN_NOTES = {
    "derived": "derived from other lines",
    "computed": "sum of its parts",
    "plug": "balancing figure to the reported total",
    "override": "changed in review",
}


def add_up(cells: Sequence[Cell]) -> Expr:
    """The sum of ``cells``: a range when they are adjacent, else one by one."""
    first, last = cells[0], cells[-1]
    if len(cells) > 1 and last.row - first.row == len(cells) - 1 and first.col == last.col:
        return total(Cells(tuple(cells)))
    out = expr(first)
    for cell in cells[1:]:
        out = out + cell
    return out


def _origin(source: ModelSource, line: Mapping[str, Any] | None) -> str:
    if line is None:
        return ""
    cited = source.cite(line["sources"])
    note = _ORIGIN_NOTES.get(line["origin"], "")
    if line["origin"] == "override" and line["note"]:
        note = f"{note}: {line['note']}"
    return f"{cited} ({note})" if cited and note else cited or note.capitalize()


def write(book: Book, source: ModelSource) -> History:
    sheet = book.sheet(NAME, tab=SLATE)
    years = source.historicals["years"]
    first_source = 1 + len(years)
    sheet.raw.set_column(0, 0, 34)
    sheet.raw.set_column(1, len(years), 14)
    sheet.raw.set_column(first_source, first_source + len(years) - 1, 40)
    sheet.title(
        f"{source.company}: historical financials",
        f"{source.currency}. Costs and cash outflows are negative. Blue figures were read from "
        "the documents cited on the right.",
    )
    lines = {(year["label"], Line(x["line"])): x for year in years for x in year["lines"]}
    cells: dict[tuple[str, Line], Cell] = {}
    row = 3
    for statement, title in SECTIONS:
        keys = [
            line
            for line in Line
            if any(
                (found := lines.get((y["label"], line))) and found["statement"] == statement
                for y in years
            )
        ]
        if not keys:
            continue
        _header(sheet, row, title, years, first_source)
        row += 1
        for line in keys:
            bold = line in PARTS
            sheet.text(row, 0, label(line.value), SUBTOTAL if bold else PLAIN)
            origins = []
            for i, year in enumerate(years):
                found = lines.get((year["label"], line))
                if found is None:
                    sheet.blank(row, 1 + i, bold=bold)
                    sheet.text(row, first_source + i, "", ASIDE)
                    continue
                amount = D(found["amount"])
                item: Expr | Decimal = amount
                parts = [c for p in PARTS.get(line, ()) if (c := cells.get((year["label"], p)))]
                if parts and (added := add_up(parts)).value == amount:
                    item = added
                cells[year["label"], line] = sheet.put(
                    row, 1 + i, item, typed=Ink.DOCUMENT, bold=bold
                )
                origins.append(_origin(source, found))
                sheet.text(row, first_source + i, origins[-1], ASIDE)
            sheet.fit(row, [(origin, 40) for origin in origins])
            row += 1
        row += 1
    _metrics(sheet, row, years, cells)
    sheet.raw.freeze_panes(3, 1)
    return cells


def _header(
    sheet: Sheet, row: int, title: str, years: Sequence[Mapping[str, Any]], first_source: int
) -> None:
    labels = [year["label"] for year in years]
    sheet.header(row, 0, [title], right=False)
    sheet.header(row, 1, labels)
    sheet.header(row, first_source, [f"  Source {name}" for name in labels], right=False)


def _metrics(
    sheet: Sheet,
    row: int,
    years: Sequence[Mapping[str, Any]],
    cells: Mapping[tuple[str, Line], Cell],
) -> None:
    """Corporate finance metrics as formulas, defined as in ``fin_engine.kpis``."""
    sheet.header(row, 0, ["Key metrics"], right=False)
    sheet.header(row, 1, [year["label"] for year in years])
    rows: dict[str, dict[str, Expr]] = {}
    for i, year in enumerate(years):
        now = {line: c for (y, line), c in cells.items() if y == year["label"]}
        before = (
            {line: c for (y, line), c in cells.items() if y == years[i - 1]["label"]} if i else {}
        )
        for key, value in _year_metrics(now, before).items():
            rows.setdefault(key, {})[year["label"]] = value
    for key, look in _METRIC_LOOKS.items():
        if key not in rows:
            continue
        row += 1
        sheet.text(row, 0, label(key))
        for i, year in enumerate(years):
            if (metric := rows[key].get(year["label"])) is not None:
                sheet.formula(row, 1 + i, metric, look)
            else:
                sheet.blank(row, 1 + i)


_METRIC_LOOKS = {
    "revenue_growth": Look.PERCENT,
    "gross_margin": Look.PERCENT,
    "ebitda": Look.AMOUNT,
    "ebitda_margin": Look.PERCENT,
    "operating_margin": Look.PERCENT,
    "net_margin": Look.PERCENT,
    "opex_growth": Look.PERCENT,
    "opex_to_revenue": Look.PERCENT,
    "free_cash_flow": Look.AMOUNT,
    "net_cash": Look.AMOUNT,
    "debtor_days": Look.DAYS,
    "creditor_days": Look.DAYS,
}
DAYS = 365


def _year_metrics(now: Mapping[Line, Cell], before: Mapping[Line, Cell]) -> dict[str, Expr]:
    revenue = now.get(Line.REVENUE)
    if revenue is None or revenue.value == 0:
        return {}
    return {
        **_growth_and_margins(now, before, revenue),
        **_overheads(now, before, revenue),
        **_cash_and_credit(now, revenue),
    }


def _sum(of: Mapping[Line, Cell], *lines: Line) -> Expr | None:
    found = [of[line] for line in lines if line in of]
    return add_up(found) if found else None


def _growth_and_margins(
    now: Mapping[Line, Cell], before: Mapping[Line, Cell], revenue: Cell
) -> dict[str, Expr]:
    out: dict[str, Expr] = {}
    prior = before.get(Line.REVENUE)
    if prior is not None and expr(prior).number > 0:
        out["revenue_growth"] = expr(revenue) / prior - 1
    for key, line in (
        ("gross_margin", Line.GROSS_PROFIT),
        ("operating_margin", Line.OPERATING_PROFIT),
        ("net_margin", Line.NET_INCOME),
    ):
        if line in now:
            out[key] = divide(now[line], revenue)
    if Line.OPERATING_PROFIT in now:
        ebitda = expr(now[Line.OPERATING_PROFIT])
        if Line.EXCEPTIONAL_ITEMS in now:
            ebitda = ebitda - now[Line.EXCEPTIONAL_ITEMS]
        if Line.DEPRECIATION_AMORTISATION in now:
            ebitda = ebitda + now[Line.DEPRECIATION_AMORTISATION]
        out["ebitda"] = ebitda
        out["ebitda_margin"] = divide(ebitda, revenue)
    return out


OVERHEADS = (Line.DISTRIBUTION_COSTS, Line.ADMINISTRATIVE_EXPENSES)


def _overheads(
    now: Mapping[Line, Cell], before: Mapping[Line, Cell], revenue: Cell
) -> dict[str, Expr]:
    out: dict[str, Expr] = {}
    opex = _sum(now, *OVERHEADS)
    if opex is None or Line.ADMINISTRATIVE_EXPENSES not in now:
        return out
    out["opex_to_revenue"] = divide(-opex, revenue)
    prior = _sum(before, *OVERHEADS)
    if prior is not None and Line.ADMINISTRATIVE_EXPENSES in before and prior.number < 0:
        out["opex_growth"] = opex / prior - 1
    return out


def _cash_and_credit(now: Mapping[Line, Cell], revenue: Cell) -> dict[str, Expr]:
    out: dict[str, Expr] = {}
    if Line.CASH_FROM_OPERATIONS in now:
        free = expr(now[Line.CASH_FROM_OPERATIONS])
        for line in (Line.CAPEX, Line.CAPITALISED_DEVELOPMENT):
            free = free + now[line] if line in now else free
        out["free_cash_flow"] = free
    if Line.CASH in now:
        debt = _sum(
            now, Line.BORROWINGS_CURRENT, Line.BORROWINGS_NON_CURRENT, Line.LEASE_LIABILITIES
        )
        cash = expr(now[Line.CASH])
        out["net_cash"] = cash if debt is None else cash - debt
    if Line.TRADE_RECEIVABLES in now:
        out["debtor_days"] = divide(expr(now[Line.TRADE_RECEIVABLES]) * DAYS, revenue)
    costs = _sum(now, Line.COST_OF_SALES, *OVERHEADS)
    if Line.TRADE_PAYABLES in now and costs is not None:
        out["creditor_days"] = divide(expr(now[Line.TRADE_PAYABLES]) * DAYS, -costs)
    return out
