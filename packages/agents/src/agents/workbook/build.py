"""The whole workbook: a summary that switches the case, the model behind it and its checks.

Sheets: Summary, Assumptions, Historicals, Forecast and Budget (both show the case chosen on the
summary), one live model per case, Checks and Sources.
"""

import re
from collections.abc import Mapping, Sequence
from dataclasses import replace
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
    BRAND,
    CASE_COLOURS,
    GOOD,
    HAIRLINE,
    LINE,
    MINT,
    MUTED,
    NAVY,
    NOTE,
    PLAIN,
    SIGNAL,
    SLATE,
    SOFT,
    STRONG,
    SUBTOTAL,
    TEAL,
    WRAPPED,
    Book,
    Ink,
    Look,
    Sheet,
)
from agents.workbook.source import ModelSource, label
from fin_engine import Line
from fin_engine.forecast import MONTHS, FLine, lines_of

D = Decimal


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
    summary = book.sheet("Summary", tab=SIGNAL)  # first in the file, written last
    assumptions = inputs.write(book, source)
    past = history.write(book, source)
    forecast, budget = book.sheet("Forecast"), book.sheet("Budget")
    cases = [model.write(book, source, case, assumptions, past) for case in source.cases]
    if wrong := [m for case in cases for m in case.mismatches()]:
        msg = f"{len(wrong)} figures differ from the plan, first {wrong[0]}"
        raise WorkbookError(msg)
    checks = book.sheet("Checks", tab=SLATE)
    chosen = _selector(summary, checks, cases)
    _view(forecast, source, cases, chosen, cases[0].case.years, monthly=False)
    _view(budget, source, cases, chosen, [], monthly=True)
    failing, live = _checks(checks, source, past, cases)
    _summary(book, summary, source, cases, chosen=chosen, failing=failing, live=live)
    _sources(book, source)
    book.close()
    return stream.getvalue()


# --- Summary ---------------------------------------------------------------------------------


_CASE_ROW, _TILE_ROW, _TABLE_ROW = 3, 6, 10
_WIDTH = 18  # columns after the first; two of them are as wide as it
_PASS, _FAIL = "All checks pass", "A check fails: see Checks"
_TILES = ("revenue", "ebitda", "peak_funding", "runway_months")


def _selector(sheet: Sheet, checks: Sheet, cases: Sequence[CaseSheet]) -> Cell:
    """The case switch; returns the cell (in Checks) with the position of the chosen case."""
    names = [
        sheet.header(_TABLE_ROW, 1 + i, [c.case.label], fill=CASE_COLOURS[c.case.name])[0]
        for i, c in enumerate(cases)
    ]
    sheet.text(_CASE_ROW, 0, "Case shown", STRONG)
    base = cases[0].case.label
    look = sheet.book.format(
        bold=True,
        font_color=Ink.INPUT.value,
        bg_color=MINT,
        border=1,
        border_color=GOOD,
        align="center",
    )
    sheet.raw.write_string(_CASE_ROW, 1, base, look)
    picked = Cell(sheet.name, _CASE_ROW, 1, base)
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
    hint = "  Pick a case: the figures below, the first chart, Forecast and Budget follow it."
    sheet.text(_CASE_ROW, 2, hint, NOTE)
    checks.text(_CHOSEN_ROW, 0, "Case shown in Summary (position)", PLAIN)
    return checks.formula(_CHOSEN_ROW, 1, position_of(picked, Range(tuple(names))), Look.GENERAL)


def _summary(
    book: Book,
    sheet: Sheet,
    source: ModelSource,
    cases: Sequence[CaseSheet],
    *,
    chosen: Cell,
    failing: Cell,
    live: Sequence[dict[str, Cell]],
) -> None:
    last = source.base.years[-1]
    sheet.raw.set_column(0, 0, 2 * _WIDTH)
    sheet.raw.set_column(1, 5, _WIDTH)
    sheet.raw.set_column(6, 6, _WIDTH + 5)
    sheet.title(
        f"{source.company}: five-year financial model",
        f"Exported on {source.prepared_on:%d %B %Y} from the approved plan. Figures in "
        f"{source.currency or 'the reporting currency'}.",
    )
    sheet.text(_CASE_ROW + 1, 0, "Model checks", STRONG)
    sheet.formula(_CASE_ROW + 1, 1, if_(equal(failing, 0), text(_PASS), text(_FAIL)), Look.GENERAL)
    sheet.mark((_CASE_ROW + 1, 1, _CASE_ROW + 1, 1), good=_PASS, bad=_FAIL)
    _tiles(sheet, chosen, live, last)

    sheet.header(_TABLE_ROW, 0, [f"Cases compared ({last})"], right=False)
    row = _TABLE_ROW
    for key, (name, look) in _OUTCOMES.items():
        row += 1
        sheet.text(row, 0, name)
        for i, case in enumerate(live):
            sheet.formula(row, 1 + i, expr(case[key]), look)
    sheet.mark_negative((_TABLE_ROW + 1, 1, row, len(live)))
    _guide(sheet, _TABLE_ROW)
    _charts(book, sheet, cases, row + 2)
    sheet.raw.hide_row_col_headers()
    sheet.raw.fit_to_pages(1, 1)


def _tiles(sheet: Sheet, chosen: Cell, live: Sequence[dict[str, Cell]], last: str) -> None:
    """The headline figures of the case shown, each two columns wide (the first column is)."""
    label_look = {"bg_color": SOFT, "font_color": MUTED, "font_size": 9, "indent": 1}
    names = {
        "revenue": f"Revenue {last}",
        "ebitda": f"EBITDA {last}",
        "peak_funding": "New funding needed (peak)",
        "runway_months": "Cash runway without new funding",
    }
    sheet.raw.set_row(_TILE_ROW + 1, 30)
    sheet.raw.set_row(_TILE_ROW + 2, 6)
    for i, key in enumerate(_TILES):
        first = 0 if i == 0 else 2 * i - 1
        value = choose(chosen, [case[key] for case in live])
        value_look = sheet.book.format(
            num_format=_OUTCOMES[key][1].value,
            bg_color=SOFT,
            font_color=BRAND,
            font_size=18,
            bold=True,
            align="left",
            indent=1,
        )
        top = sheet.book.format(**label_look, top=5, top_color=BRAND)
        for row, look in ((_TILE_ROW, top), (_TILE_ROW + 1, value_look)):
            if i:
                sheet.raw.merge_range(row, first, row, first + 1, "", look)
        sheet.raw.write_string(_TILE_ROW, first, names[key], top)
        shown = float(value.value) if isinstance(value.value, Decimal) else value.value
        sheet.raw.write_formula(
            _TILE_ROW + 1, first, f"={value.text(sheet.name)}", value_look, shown
        )
    sheet.mark_negative((_TILE_ROW + 1, 0, _TILE_ROW + 1, 6))


def _guide(sheet: Sheet, row: int) -> None:
    """What the colours mean, beside the comparison."""
    first = 5
    sheet.header(row, first, ["What the colours mean", ""], right=False)
    samples = (
        (Ink.INPUT, "Assumption: change it"),
        (Ink.DOCUMENT, "Read from a document"),
        (Ink.FORMULA, "Calculated"),
    )
    for ink, meaning in samples:
        row += 1
        sheet.number(row, first, D(1234), ink=ink)
        sheet.text(row, first + 1, meaning, replace(NOTE, indent=True, rule=HAIRLINE))
    notes = (
        "Changes made here stay in this file. To keep",
        "them in the plan, change the input in the app,",
        "where it is recorded with its reason.",
    )
    for note in notes:
        row += 1
        sheet.text(row, first, note, NOTE)


def _charts(book: Book, sheet: Sheet, cases: Sequence[CaseSheet], row: int) -> None:
    first = cases[0]
    years = first.years

    def styled(chart: object, title: str) -> None:
        font = {"name": "Arial", "size": 9, "color": MUTED}
        chart.set_title(  # type: ignore[attr-defined]
            {
                "name": title,
                "overlay": False,
                "name_font": {"name": "Arial", "size": 11, "color": NAVY},
            }
        )
        chart.set_legend({"position": "bottom", "font": font})  # type: ignore[attr-defined]
        chart.set_x_axis({"num_font": font, "label_position": "low", "line": {"color": LINE}})  # type: ignore[attr-defined]
        chart.set_y_axis(  # type: ignore[attr-defined]
            {
                "num_font": font,
                "num_format": '0.0,,"m"',
                "line": {"none": True},
                "major_gridlines": {"visible": True, "line": {"color": HAIRLINE}},
            }
        )
        chart.set_chartarea({"border": {"color": HAIRLINE}})  # type: ignore[attr-defined]
        chart.set_size({"width": 515, "height": 300})  # type: ignore[attr-defined]

    columns = book.file.add_chart({"type": "column"})
    view = _view_rows()
    for line, colour in ((FLine.REVENUE, BRAND), (FLine.EBITDA, "#9DBCD5")):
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
    for case in cases:
        colour = CASE_COLOURS[case.case.name]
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
    sheet.raw.insert_chart(row, 3, lines, {"x_offset": 12})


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
    sheet.title(f"{source.company}: {title}", "Case shown (change it in Summary)")
    shown = choose(chosen, [_name_cell(c) for c in cases])
    band = {"bg_color": NAVY, "bottom": 2, "bottom_color": SIGNAL}
    look = sheet.book.format(bold=True, font_color=TEAL, align="right", **band)
    sheet.raw.write_formula(1, 1, f"={shown.text(sheet.name)}", look, shown.value)
    rows = _view_rows()
    for statement, heading in STATEMENTS:
        lines = list(lines_of(statement))
        header = rows[lines[0]] - 1
        sheet.header(header, 0, [heading], right=False)
        for i, (name, col) in enumerate(zip(names, columns, strict=True)):
            fill = SLATE if col == model.ACTUAL else NAVY if monthly and i == MONTHS else BRAND
            sheet.header(header, 1 + i, [name], fill=fill)
        for line in lines:
            row, bold = rows[line], line in TOTALS
            sheet.text(row, 0, label(line.value), SUBTOTAL if bold else PLAIN)
            for i, col in enumerate(columns):
                if (line, col) in first.cells:
                    options = [case.at(line, col) for case in cases]
                    sheet.formula(row, 1 + i, choose(chosen, options), bold=bold)
                else:
                    sheet.blank(row, 1 + i, bold=bold)
    sheet.raw.freeze_panes(_VIEW_HEADER + 1, 1)


def _name_cell(case: CaseSheet) -> Cell:
    """The cell of the summary that names the case (the header of its column)."""
    position = {"base": 1, "upside": 2, "downside": 3}[case.case.name]
    return Cell("Summary", _TABLE_ROW, position, case.case.label)


# --- Checks ----------------------------------------------------------------------------------


_CHOSEN_ROW = 5
_SAME, _CHANGED = "As approved", "Inputs changed"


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
    sheet.title("Checks", "Recalculated with the model. A check passes within the tolerance.")
    sheet.text(3, 0, "Tolerance (rounding of the statements read)")
    tolerance = sheet.number(3, 1, _tolerance(source))
    sheet.text(4, 0, "Failing checks")
    row = 7
    sheet.header(row, 0, ["Check"], right=False)
    sheet.header(row, 1, ["Largest difference", "Result"])
    flags: list[Cell] = []

    def check(name: str, difference: Operand) -> None:
        nonlocal row
        row += 1
        sheet.text(row, 0, name)
        found = sheet.formula(row, 1, difference, Look.AMOUNT)
        flags.append(sheet.formula(row, 2, if_(less(tolerance, found), 1, 0), Look.RESULT))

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
    failing = sheet.formula(4, 1, total(Range(tuple(flags))), Look.GENERAL)
    sheet.mark((flags[0].row, 2, row, 2), good=0, bad=1)

    row, live = _compare(sheet, row + 2, cases)

    row += 2
    sheet.header(row, 0, ["Points for review", *[""] * 4], right=False)
    for message in _points(source):
        row += 1
        sheet.raw.merge_range(row, 0, row, 4, "", sheet.book.format())
        sheet.text(row, 0, message, WRAPPED)
        sheet.fit(row, [(message, 136)])
    return failing, live


def _compare(
    sheet: Sheet, row: int, cases: Sequence[CaseSheet]
) -> tuple[int, list[dict[str, Cell]]]:
    """Each case's outcome beside the approved one; returns the last row and the outcomes."""
    sheet.header(row, 0, ["Against the approved plan"], right=False)
    sheet.header(row, 1, ["In this file", "Approved", "Difference", ""])
    first_compared = row + 1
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
                approved = sheet.number(row, 2, expr(cells[key]).number, look, ink=Ink.RECORD)
                gap = sheet.formula(row, 3, expr(cells[key]) - approved, look)
                same = less(absolute(gap), 1)
                sheet.formula(row, 4, if_(same, text(_SAME), text(_CHANGED)), Look.GENERAL)
            else:
                for col in (2, 3, 4):
                    sheet.blank(row, col)
        live.append(cells)
    sheet.mark((first_compared, 4, row, 4), good=_SAME, bad=_CHANGED)
    return row, live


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
    sheet = book.sheet("Sources", tab=SLATE)
    for col, width in enumerate((36, 30, 8, 90)):
        sheet.raw.set_column(col, col, width)
    sheet.title("Sources", "What the documents say, as found on the page cited.")
    row = 3
    sheet.header(row, 0, ["Figure or statement", "Document", "Page", "Quote"], right=False)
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
        sheet.fit(row, [(fact["label"], 36), (fact["quote"], 90)])
    sheet.raw.autofilter(3, 0, max(row, 4), 3)
    sheet.raw.freeze_panes(4, 0)
    risks = source.assumptions.get("risks", [])
    if risks:
        row += 2
        sheet.header(row, 0, ["Risks noted in the documents", "", "", ""], right=False)
        for risk in risks:
            row += 1
            sheet.text(row, 0, source.cite(risk["sources"]), WRAPPED)
            sheet.raw.merge_range(row, 1, row, 3, "", book.format())
            sheet.text(row, 1, risk["text"], WRAPPED)
            sheet.fit(row, [(risk["text"], 128)])
