"""The whole workbook: a summary that switches the case, the model behind it and its checks.

Sheets: Summary, Assumptions, Historicals, Forecast and Budget (both show the case chosen on the
summary), one live model per case, Checks and Sources.
"""

import re
from collections.abc import Mapping, Sequence
from decimal import Decimal
from io import BytesIO
from typing import Any

from agents.workbook import history, inputs, model
from agents.workbook.expr import (
    Cell,
    Expr,
    Operand,
    Range,
    absolute,
    choose,
    equal,
    expr,
    if_,
    less,
    position_of,
    text,
    total,
)
from agents.workbook.model import STATEMENTS, TOTALS, CaseSheet, outcome, worst_difference
from agents.workbook.sheet import (
    HEADER,
    HEADER_RIGHT,
    NOTE,
    PLAIN,
    SECTION,
    SUBTOTAL,
    TITLE,
    WRAPPED,
    Book,
    Ink,
    Look,
    Sheet,
)
from agents.workbook.source import ModelSource, label
from fin_engine import Line
from fin_engine.forecast import FLine, lines_of

D = Decimal
MONTHS_IN_YEAR = 12


class WorkbookError(ValueError):
    """The formulas do not reproduce the plan, so the file must not be handed out."""


_OUTCOMES = {
    "revenue": ("Revenue", Look.AMOUNT),
    "ebitda": ("EBITDA", Look.AMOUNT),
    "ebitda_margin": ("EBITDA margin", Look.PERCENT),
    "net_income": ("Net income", Look.AMOUNT),
    "peak_funding": ("Funding needed (peak)", Look.AMOUNT),
    "equity_raised": ("of which new equity", Look.AMOUNT),
    "peak_debt": ("New debt drawn (peak)", Look.AMOUNT),
    "first_funding_period": ("Cash below the minimum in", Look.GENERAL),
    "cash_out_period": ("Cash would run out in", Look.GENERAL),
    "runway_months": ("Cash runway without new funding", Look.MONTHS),
}
_APPROVED = ("revenue", "ebitda", "net_income", "peak_funding")


def build(source: ModelSource) -> bytes:
    """The workbook as ``.xlsx`` bytes.

    Raises ``WorkbookError`` when a formula does not give the figure stored in the plan (e.g. a
    plan computed by an older engine): the stage has to run again before it can be exported.
    """
    stream = BytesIO()
    book = Book(stream)
    book.file.set_properties(
        {
            "title": f"{source.company}: five-year financial model",
            "comments": f"Exported on {source.prepared_on.isoformat()}",
        }
    )
    summary = book.sheet("Summary", tab="#EA3546")  # first in the file, written last
    assumptions = inputs.write(book, source)
    past = history.write(book, source)
    forecast, budget = book.sheet("Forecast"), book.sheet("Budget")
    cases = [model.write(book, source, case, assumptions, past) for case in source.cases]
    if wrong := [m for case in cases for m in case.mismatches()]:
        msg = f"{len(wrong)} figures differ from the plan, first {wrong[0]}"
        raise WorkbookError(msg)
    checks = book.sheet("Checks", tab="#128A5C")
    chosen = _selector(book, summary, source, cases)
    _view(forecast, source, cases, chosen, cases[0].case.years, monthly=False)
    _view(budget, source, cases, chosen, [], monthly=True)
    failing, live = _checks(checks, source, past, cases)
    _summary(book, summary, source, cases, failing=failing, live=live)
    _sources(book, source)
    book.close()
    return stream.getvalue()


# --- Summary ---------------------------------------------------------------------------------


_CASE_ROW, _TABLE_ROW = 3, 7


def _selector(book: Book, sheet: Sheet, source: ModelSource, cases: Sequence[CaseSheet]) -> Cell:
    """The case switch; returns the cell with the position of the chosen case."""
    names = [
        sheet.text(_TABLE_ROW, 1 + i, case.case.label, HEADER_RIGHT) for i, case in enumerate(cases)
    ]
    sheet.text(_CASE_ROW, 0, "Case shown", SUBTOTAL)
    look = book.format(
        bold=True, font_color=Ink.INPUT.value, bg_color="#FFF9DB", border=1, align="center"
    )
    sheet.raw.write_string(_CASE_ROW, 1, source.base.label, look)
    picked = Cell(sheet.name, _CASE_ROW, 1, source.base.label)
    sheet.raw.data_validation(
        _CASE_ROW,
        1,
        _CASE_ROW,
        1,
        {
            "validate": "list",
            "source": [c.case.label for c in cases],
            "error_title": "Unknown case",
            "error_message": "Pick one of the cases in the list.",
        },
    )
    sheet.text(
        _CASE_ROW,
        2,
        "Pick a case: the Forecast and Budget sheets and the first chart follow it."
        if len(cases) > 1
        else "Only the base case: export again once the scenarios have run.",
        NOTE,
    )
    sheet.text(_CASE_ROW + 1, 0, "Case number", NOTE)
    return sheet.formula(_CASE_ROW + 1, 1, position_of(picked, Range(tuple(names))), Look.GENERAL)


def _summary(
    book: Book,
    sheet: Sheet,
    source: ModelSource,
    cases: Sequence[CaseSheet],
    *,
    failing: Cell,
    live: Sequence[dict[str, Cell]],
) -> None:
    last = source.base.years[-1]
    width = max(len(cases), 3)
    sheet.raw.set_column(0, 0, 36)
    sheet.raw.set_column(1, width, 18)
    sheet.raw.set_column(width + 1, 8, 13)
    sheet.text(0, 0, f"{source.company}: five-year financial model", TITLE)
    sheet.text(
        1,
        0,
        f"Exported on {source.prepared_on:%d %B %Y} from the reviewed plan. Figures in "
        f"{source.currency or 'the reporting currency'}.",
        NOTE,
    )
    sheet.text(_TABLE_ROW, 0, f"Cases compared ({last})", HEADER)
    row = _TABLE_ROW
    for key, (name, look) in _OUTCOMES.items():
        row += 1
        sheet.text(row, 0, name)
        for i, case in enumerate(live):
            sheet.formula(row, 1 + i, expr(case[key]), look)
    row += 2
    sheet.text(row, 0, "Model checks", SUBTOTAL)
    sheet.formula(
        row,
        1,
        if_(equal(failing, 0), text("All checks pass"), text("A check fails: see Checks")),
        Look.GENERAL,
        bold=True,
    )
    row += 2
    sheet.text(row, 0, "How to use it", SUBTOTAL)
    guide = (
        ("1,234", Ink.INPUT, "Blue: a typed number. Change it and the model recalculates."),
        ("1,234", Ink.FORMULA, "Black: a formula on the same sheet."),
        ("1,234", Ink.LINK, "Green: a link to another sheet."),
    )
    for sample, ink, meaning in guide:
        row += 1
        fill = {"bg_color": "#FFF9DB"} if ink is Ink.INPUT else {}
        sheet.raw.write_string(
            row, 0, sample, book.format(font_color=ink.value, align="right", **fill)
        )
        sheet.text(row, 1, meaning, NOTE)
    row += 1
    sheet.text(
        row,
        0,
        "Changes made here stay in this file. To keep them in the plan, override the input in "
        "the app, where the change is recorded with its reason.",
        NOTE,
    )
    _charts(book, sheet, cases, row + 2)


def _charts(book: Book, sheet: Sheet, cases: Sequence[CaseSheet], row: int) -> None:
    first = cases[0]
    years = first.years

    def styled(chart: object, title: str) -> None:
        font = {"name": "Arial", "size": 9}
        chart.set_title(  # type: ignore[attr-defined]
            {"name": title, "overlay": False, "name_font": {"name": "Arial", "size": 11}}
        )
        chart.set_legend({"position": "bottom", "font": font})  # type: ignore[attr-defined]
        chart.set_x_axis({"num_font": font, "label_position": "low"})  # type: ignore[attr-defined]
        chart.set_y_axis(  # type: ignore[attr-defined]
            {
                "num_font": font,
                "num_format": "#,##0",
                "major_gridlines": {"visible": True, "line": {"color": "#E3E8EF"}},
            }
        )
        chart.set_size({"width": 560, "height": 300})  # type: ignore[attr-defined]

    columns = book.file.add_chart({"type": "column"})
    view = _view_rows()
    for line, colour in ((FLine.REVENUE, "#154E76"), (FLine.EBITDA, "#EA3546")):
        at = view[line]
        columns.add_series(
            {
                "name": label(line.value),
                "categories": ["Forecast", _VIEW_HEADER, years[0], _VIEW_HEADER, years[-1]],
                "values": ["Forecast", at, years[0], at, years[-1]],
                "fill": {"color": colour},
                "gap": 80,
            }
        )
    styled(columns, "Revenue and EBITDA, case shown")
    sheet.raw.insert_chart(row, 0, columns)

    lines = book.file.add_chart({"type": "line"})
    header = first.labels[years[0]].row
    for case, colour in zip(cases, ("#154E76", "#128A5C", "#EA3546"), strict=False):
        at = case.rows["outstanding"]
        lines.add_series(
            {
                "name": case.case.label,
                "categories": [case.name, header, years[0], header, years[-1]],
                "values": [case.name, at, years[0], at, years[-1]],
                "line": {"color": colour, "width": 2.25},
                "marker": {"type": "circle", "size": 5, "fill": {"color": colour}},
            }
        )
    styled(lines, "New funding needed to date, by case")
    sheet.raw.insert_chart(row, 4, lines)


# --- The case shown --------------------------------------------------------------------------


_VIEW_HEADER = 3


def _view_rows() -> dict[FLine, int]:
    """The statement rows of the Forecast and Budget sheets."""
    rows, row = {}, _VIEW_HEADER
    for statement, _ in STATEMENTS:
        for line in lines_of(statement):
            row += 1
            rows[line] = row
        row += 2
    return rows


def _view(
    sheet: Sheet,
    source: ModelSource,
    cases: Sequence[CaseSheet],
    chosen: Cell,
    years: Sequence[str],
    *,
    monthly: bool,
) -> None:
    """The statements of the case picked on the summary, laid out to read or print."""
    first = cases[0]
    if monthly:
        columns = [*first.months, first.years[0]]
        names = [*(str(first.labels[c].value) for c in first.months), first.case.years[0]]
        title = f"monthly budget {first.case.years[0]}"
    else:
        columns = [model.ACTUAL, *first.years]
        names = [str(first.labels[model.ACTUAL].value), *years]
        title = "five-year forecast"
    sheet.raw.set_column(0, 0, 36)
    sheet.raw.set_column(1, len(columns), 13)
    sheet.text(0, 0, f"{source.company}: {title}", TITLE)
    sheet.text(1, 0, "Case shown (change it in Summary)", NOTE)
    sheet.formula(1, 1, choose(chosen, [_name_cell(c) for c in cases]), Look.GENERAL, bold=True)
    rows = _view_rows()
    for statement, heading in STATEMENTS:
        lines = list(lines_of(statement))
        header = rows[lines[0]] - 1
        sheet.text(header, 0, heading, HEADER)
        for i, name in enumerate(names):
            sheet.text(header, 1 + i, name, HEADER_RIGHT)
        for line in lines:
            row, bold = rows[line], line in TOTALS
            sheet.text(row, 0, label(line.value), SUBTOTAL if bold else PLAIN)
            for i, col in enumerate(columns):
                if (line, col) in first.cells:
                    options = [case.at(line, col) for case in cases]
                    sheet.formula(row, 1 + i, choose(chosen, options), bold=bold)
    sheet.raw.freeze_panes(_VIEW_HEADER + 1, 1)


def _name_cell(case: CaseSheet) -> Cell:
    """The cell of the summary that names the case (the header of its column)."""
    position = {"base": 1, "upside": 2, "downside": 3}[case.case.name]
    return Cell("Summary", _TABLE_ROW, position, case.case.label)


# --- Checks ----------------------------------------------------------------------------------


def _checks(
    sheet: Sheet, source: ModelSource, past: history.History, cases: Sequence[CaseSheet]
) -> tuple[Cell, list[dict[str, Cell]]]:
    """Live checks, the comparison with the reviewed plan, and the points left for review.

    Returns the number of failing checks and the cells with each case's outcome.
    """
    sheet.raw.set_column(0, 0, 58)
    sheet.raw.set_column(1, 1, 18)
    sheet.raw.set_column(2, 3, 18)
    sheet.raw.set_column(4, 4, 24)
    sheet.text(0, 0, "Checks", TITLE)
    sheet.text(1, 0, "Recalculated with the model. A check passes within the tolerance.", NOTE)
    sheet.text(3, 0, "Tolerance (rounding of the statements read)", SUBTOTAL)
    tolerance = sheet.number(3, 1, _tolerance(source))
    sheet.text(4, 0, "Failing checks", SUBTOTAL)
    row = 6
    for col, name in enumerate(("Check", "Largest difference", "1 = fails")):
        sheet.text(row, col, name, HEADER if col == 0 else HEADER_RIGHT)
    flags: list[Cell] = []

    def check(name: str, difference: Operand) -> None:
        nonlocal row
        row += 1
        sheet.text(row, 0, name)
        found = sheet.formula(row, 1, difference, Look.AMOUNT)
        flags.append(sheet.formula(row, 2, if_(less(tolerance, found), 1, 0), Look.GENERAL))

    for year in source.historicals["years"]:
        for name, item in _history_checks(past, year["label"]):
            check(f"{year['label']} actuals: {name}", item)
    for case in cases:
        check(f"{case.name}: opening balance sheet balances", _opening_gap(case))
        check(f"{case.name}: balance sheet balances", worst_difference(case, "check_balance"))
        check(f"{case.name}: cash reconciles", worst_difference(case, "check_cash"))
        check(
            f"{case.name}: cash flow agrees with the balance sheet",
            worst_difference(case, "check_match"),
        )
        spread = expr(case.at("budget_revenue", case.years[0])) - case.at(
            FLine.REVENUE, case.years[0]
        )
        check(f"{case.name}: the months add up to the budget year", absolute(spread))
    failing = sheet.formula(4, 1, total(Range(tuple(flags))), Look.GENERAL, bold=True)

    row += 2
    titles = ("Against the plan as reviewed", "In this file", "Reviewed", "Difference", "")
    for col, name in enumerate(titles):
        sheet.text(row, col, name, HEADER if col == 0 else HEADER_RIGHT)
    live: list[dict[str, Cell]] = []
    for case in cases:
        found = outcome(case)
        cells: dict[str, Cell] = {}
        for key, item in found.items():
            row += 1
            name, look = _OUTCOMES[key]
            last = f" {case.case.years[-1]}" if key in ("revenue", "ebitda", "net_income") else ""
            sheet.text(row, 0, f"{case.name}: {name}{last}")
            cells[key] = sheet.formula(row, 1, item, look)
            if key in _APPROVED:
                approved = sheet.record(row, 2, expr(cells[key]).number, look)
                gap = sheet.formula(row, 3, expr(cells[key]) - approved, look)
                same = less(absolute(gap), 1)
                sheet.formula(
                    row, 4, if_(same, text("As reviewed"), text("Inputs changed")), Look.GENERAL
                )
        live.append(cells)

    row += 2
    sheet.band(row, 4, "Points for review", HEADER)
    for message in _points(source):
        row += 1
        sheet.raw.merge_range(row, 0, row, 4, "", sheet.book.format(text_wrap=True, valign="top"))
        sheet.text(row, 0, message, WRAPPED)
        sheet.raw.set_row(row, 14 * (1 + len(message) // 125))
    return failing, live


def _tolerance(source: ModelSource) -> Decimal:
    """What the statements read from the documents tie to (they may be printed in thousands)."""
    checks = [
        *source.historicals.get("checks", []),
        *(c for case in source.cases for c in case.forecast.get("checks", [])),
    ]
    passed = [abs(D(c["difference"])) for c in checks if c["passed"]]
    return max([D(1), *passed]).to_integral_value(rounding="ROUND_CEILING")


def _history_checks(past: history.History, year: str) -> list[tuple[str, Expr]]:
    def gap(whole: Line, *parts: Line) -> Expr | None:
        cells = [past.get((year, line)) for line in (whole, *parts)]
        if any(c is None for c in cells):
            return None
        first, *rest = [c for c in cells if c is not None]
        difference = expr(first)
        for cell in rest:
            difference = difference - cell
        return absolute(difference)

    found = (
        (
            "balance sheet balances",
            gap(Line.TOTAL_ASSETS, Line.TOTAL_LIABILITIES, Line.TOTAL_EQUITY),
        ),
        ("cash reconciles", gap(Line.CLOSING_CASH, Line.OPENING_CASH, Line.NET_CHANGE_IN_CASH)),
        ("cash flow agrees with the balance sheet", gap(Line.CLOSING_CASH, Line.CASH)),
    )
    return [(name, item) for name, item in found if item is not None]


def _opening_gap(case: CaseSheet) -> Expr:
    return absolute(case.at("check_balance", model.ACTUAL))


def _points(source: ModelSource) -> list[str]:
    out = [
        f"{i['period']}: {i['message']}" if i["period"] else i["message"]
        for i in source.historicals.get("issues", [])
    ]
    for case in source.cases:
        out += [f"{case.label} case: {i['message']}" for i in case.forecast.get("issues", [])]
    out += [
        f"{label(d['key'])}: {w}"
        for d in source.assumptions.get("drivers", [])
        for w in d.get("warnings", [])
    ]
    # Messages name lines by key ("total_liabilities"); people read words.
    return list(dict.fromkeys(re.sub(r"(?<=[a-z])_(?=[a-z])", " ", m) for m in out)) or ["None"]


# --- Sources ---------------------------------------------------------------------------------


def _sources(book: Book, source: ModelSource) -> None:
    """The quote behind every cited figure, and the risks read from the documents."""
    sheet = book.sheet("Sources")
    for col, width in enumerate((36, 30, 8, 90)):
        sheet.raw.set_column(col, col, width)
    sheet.text(0, 0, "Sources", TITLE)
    sheet.text(1, 0, "What the documents say, as found on the page cited.", NOTE)
    row = 3
    for col, name in enumerate(("Figure or statement", "Document", "Page", "Quote")):
        sheet.text(row, col, name, HEADER)
    distinct: dict[tuple[str, int, str, str], Mapping[str, Any]] = {}
    for fact in source.facts().values():
        page = fact.get("page") or 0
        distinct.setdefault((source.document(fact), page, fact["label"], fact["quote"]), fact)
    facts = sorted(distinct.values(), key=lambda f: (source.document(f), f.get("page") or 0))
    for fact in facts:
        row += 1
        sheet.text(row, 0, fact["label"], WRAPPED)
        sheet.text(row, 1, source.document(fact), WRAPPED)
        sheet.text(row, 2, str(fact.get("page") or ""), WRAPPED)
        sheet.text(row, 3, fact["quote"], WRAPPED)
    sheet.raw.autofilter(3, 0, max(row, 4), 3)
    sheet.raw.freeze_panes(4, 0)
    risks = source.assumptions.get("risks", [])
    if risks:
        row += 2
        sheet.band(row, 3, "Risks noted in the documents", SECTION)
        for risk in risks:
            row += 1
            sheet.text(row, 0, source.cite(risk["sources"]), WRAPPED)
            sheet.raw.merge_range(row, 1, row, 3, "", book.format(text_wrap=True, valign="top"))
            sheet.text(row, 1, risk["text"], WRAPPED)
