"""The Assumptions sheet: every input of every case, where it comes from and why.

The base case holds typed numbers. Upside and downside are formulas on it (base plus the stated
change, kept in range), so changing the base moves the three cases as it does in the app; an
input someone set for one case is a typed number there.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from agents.report.content import METHOD_LABELS, ORIGIN_LABELS
from agents.workbook.expr import Cell, expr, largest, smallest
from agents.workbook.sheet import (
    ASIDE,
    CASE_COLOURS,
    LOOK_OF_UNIT,
    TEAL,
    WRAPPED,
    Book,
    Ink,
    Look,
    Sheet,
)
from agents.workbook.source import Case, ModelSource, label
from fin_engine import Method, Unit
from fin_engine.forecast import INPUT_SPECS, Input, InputOrigin

D = Decimal
NAME = "Assumptions"
CHANGE, FIRST_YEAR = 1, 2


@dataclass(frozen=True)
class Assumptions:
    values: Mapping[tuple[str, str], Sequence[Cell]]  # (case, input) → one cell per year
    h1_share: Cell | None


def _why(source: ModelSource, spec: Mapping[str, Any], driver: Mapping[str, Any]) -> str:
    """The reason for each value; years are named only when their reasons differ."""
    reasons: dict[str, list[str]] = {}
    for v in spec["values"]:
        if v["override"]:
            reason = f"{v['override']['reason']} ({source.person(v['override']['author'])})"
        elif v["origin"] == InputOrigin.DRIVER.value:
            override = driver.get("override")
            reason = (
                f"{override['reason']} ({source.person(override['author'])})"
                if override
                else driver.get("rationale", "")
            )
        else:
            reason = v["note"]
        reasons.setdefault(reason, []).append(v["year"])
    if len(reasons) == 1:
        return next(iter(reasons))
    return "; ".join(f"{', '.join(years)}: {reason}" for reason, years in reasons.items())


def _set_by(spec: Mapping[str, Any], driver: Mapping[str, Any]) -> str:
    origins = []
    for v in spec["values"]:
        if v["origin"] == InputOrigin.DRIVER.value:
            origins.append(METHOD_LABELS.get(driver.get("method", ""), "Approved driver"))
        else:
            origins.append(ORIGIN_LABELS.get(v["origin"], v["origin"]))
    return " / ".join(dict.fromkeys(origins))


def _cited(source: ModelSource, spec: Mapping[str, Any], driver: Mapping[str, Any]) -> str:
    """The pages behind the input; a number a person typed rests on their reason instead."""
    origins = {v["origin"] for v in spec["values"]}
    if driver.get("method") == Method.OVERRIDE.value:
        origins.discard(InputOrigin.DRIVER.value)
    ids: list[str] = []
    if origins & {InputOrigin.DRIVER.value, InputOrigin.RAMP.value}:
        ids += driver.get("sources", [])
    if InputOrigin.RAMP.value in origins:
        ids = [*(driver.get("target") or {}).get("sources", []), *ids]
    return source.cite(ids)


def write(book: Book, source: ModelSource) -> Assumptions:
    sheet = book.sheet(NAME, tab=TEAL)
    years = source.base.years
    set_by = FIRST_YEAR + len(years)
    why, cited, low, high = set_by + 1, set_by + 2, set_by + 3, set_by + 4
    sheet.raw.set_column(0, 0, 30)
    sheet.raw.set_column(CHANGE, set_by - 1, 13)
    sheet.raw.set_column(set_by, set_by, 26)
    sheet.raw.set_column(why, why, 62)
    sheet.raw.set_column(cited, cited, 44)
    sheet.raw.set_column(low, high, 9)
    sheet.title(
        "Assumptions",
        "Change the numbers on mint: every sheet recalculates. Upside and downside follow the "
        "base case plus their stated change, unless a number was typed for that case.",
    )

    values: dict[tuple[str, str], list[Cell]] = {}
    bounds: dict[str, tuple[Cell, Cell]] = {}
    row = 3
    for case in source.cases:
        is_base = case is source.base
        fill = CASE_COLOURS[case.name]
        limits_shown = ("Lowest", "Highest") if is_base else ("", "")
        sheet.header(row, 0, [f"{case.label} case"], fill=fill, right=False)
        sheet.header(row, CHANGE, ["" if is_base else "Change / level", *years], fill=fill)
        sheet.header(row, set_by, ["  Set by", "  Why", "  Source"], fill=fill, right=False)
        sheet.header(row, low, limits_shown, fill=fill)
        row += 1
        for spec in case.inputs:
            key = spec["key"]
            look = LOOK_OF_UNIT[spec["unit"]]
            driver = source.drivers().get(key, {})
            sheet.text(row, 0, label(key), WRAPPED)
            if is_base:
                sheet.blank(row, CHANGE)
                if spec["unit"] != Unit.AMOUNT.value:
                    limits = INPUT_SPECS[Input(key)]
                    bounds[key] = (
                        sheet.number(row, low, limits.minimum, look, ink=Ink.RECORD),
                        sheet.number(row, high, limits.maximum, look, ink=Ink.RECORD),
                    )
                cells = [
                    sheet.number(row, FIRST_YEAR + i, D(v["value"]), look)
                    for i, v in enumerate(spec["values"])
                ]
            else:
                base = values[source.base.name, key]
                cells = _case_row(
                    sheet, row, case, spec=spec, base=base, bounds=bounds.get(key), look=look
                )
                sheet.blank(row, low)
                sheet.blank(row, high)
            values[case.name, key] = cells
            reason, pages = _why(source, spec, driver), _cited(source, spec, driver)
            sheet.text(row, set_by, _set_by(spec, driver), ASIDE)
            sheet.text(row, why, reason, ASIDE)
            sheet.text(row, cited, pages, ASIDE)
            sheet.fit(row, [(reason, 62), (pages, 44)])
            row += 1
        row += 1

    h1 = _budget_shape(sheet, row, source, why=why, last_col=high)
    sheet.raw.freeze_panes(3, 1)
    return Assumptions(values, h1)


def _budget_shape(
    sheet: Sheet, row: int, source: ModelSource, *, why: int, last_col: int
) -> Cell | None:
    """How the budget year splits into halves, when the documents say so."""
    budget = source.base.forecast["budget"]
    if budget["h1_revenue_share"] is None:
        return None
    sheet.header(row, 0, ["Budget shape", *[""] * last_col], right=False)
    row += 1
    sheet.text(row, 0, "Revenue in the first half", WRAPPED)
    sheet.text(row, why, "Last year's split of revenue between the two halves", ASIDE)
    sheet.text(row, why + 1, source.cite([budget["h1_source"]]), ASIDE)
    return sheet.number(row, FIRST_YEAR, D(budget["h1_revenue_share"]), Look.PERCENT)


def _case_row(
    sheet: Sheet,
    row: int,
    case: Case,
    *,
    spec: Mapping[str, Any],
    base: Sequence[Cell],
    bounds: tuple[Cell, Cell] | None,
    look: Look,
) -> list[Cell]:
    move = case.adjustments.get(spec["key"])
    moved = any(v["origin"] == InputOrigin.SCENARIO.value for v in spec["values"])
    change: Cell | None = None
    if move is not None and moved:
        typed = D(move["delta"] if move.get("level") is None else move["level"])
        change = sheet.number(row, CHANGE, typed, look)
    else:
        sheet.blank(row, CHANGE)
    cells = []
    for i, v in enumerate(spec["values"]):
        value = D(v["value"])
        item: Any = value
        if v["origin"] == InputOrigin.SCENARIO.value and move is not None and change is not None:
            wanted = expr(change) if move.get("level") is not None else expr(base[i]) + change
            item = largest(bounds[0], smallest(bounds[1], wanted)) if bounds else wanted
        elif v["origin"] != InputOrigin.OVERRIDE.value:
            item = expr(base[i])
        if not isinstance(item, Decimal) and item.value != value:
            item = value  # the stored case says otherwise: keep what was approved
        cells.append(sheet.put(row, FIRST_YEAR + i, item, look))
    return cells
