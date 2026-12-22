"""Writes cells with the workbook's conventions: one font, the Assiduous palette, and a colour
that says what a cell is.

Blue on mint is an assumption (change it), plain blue a figure read from the documents, dark a
calculation. Text always goes through ``write_string``: company names, document quotes and
reasons come from uploads and people, and must never be read as a formula.
"""

from collections.abc import Sequence
from dataclasses import dataclass, replace
from decimal import Decimal
from enum import StrEnum
from typing import Any

import xlsxwriter

from agents.workbook.expr import Cell, Expr, Operand, expr
from fin_engine import Unit

FONT = "Arial"
# The palette of the web app (apps/web/src/app/globals.css).
NAVY, BRAND, SLATE, MUTED = "#121926", "#154E76", "#697586", "#4B5565"
SOFT, SHADE, HAIRLINE, LINE = "#E6EEF5", "#EEF2F6", "#E3E8EF", "#CDD5DF"
SIGNAL, MINT, MINT_LINE, TEAL = "#EA3546", "#E3FBEF", "#BFE8D4", "#BFFFE1"
GOOD, GOOD_FILL, BAD, BAD_FILL = "#0E7049", "#DCF7EA", "#B42335", "#FDECEE"
CASE_COLOURS = {"base": BRAND, "upside": GOOD, "downside": BAD}
ROW_HEIGHT, LINE_HEIGHT = 18, 13


class Ink(StrEnum):
    INPUT = "#1F4FD8"  # an assumption, meant to be changed
    DOCUMENT = "#1D4ED8"  # read from a document: typed, but not an assumption
    FORMULA = NAVY
    RECORD = MUTED  # kept for comparison or as a limit


class Look(StrEnum):
    AMOUNT = '#,##0;(#,##0);"-"'
    PERCENT = '0.0%;(0.0%);"-"'
    DAYS = '0" days";(0" days");"-"'
    MONTHS = '0.0" months"'
    FACTOR = '0.0000;(0.0000);"-"'
    RESULT = '[=0]"Pass";[=1]"Fails";General'
    YES = '[=0]"-";[=1]"yes";General'
    GENERAL = "General"


LOOK_OF_UNIT = {
    Unit.AMOUNT.value: Look.AMOUNT,
    Unit.RATIO.value: Look.PERCENT,
    Unit.DAYS.value: Look.DAYS,
    Unit.COUNT.value: Look.AMOUNT,
}


@dataclass(frozen=True, slots=True)
class Text:
    """Looks of a text cell."""

    bold: bool = False
    size: int = 10
    colour: str = NAVY
    fill: str | None = None
    wrap: bool = False
    right: bool = False
    indent: bool = False
    rule: str | None = None  # colour of the line under the cell


PLAIN = Text(rule=HAIRLINE)
STRONG = Text(bold=True)
NOTE = Text(colour=MUTED)
WRAPPED = Text(wrap=True, rule=HAIRLINE)
ASIDE = Text(wrap=True, indent=True, colour=MUTED, size=9, rule=HAIRLINE)  # beside the numbers
SUBTOTAL = Text(bold=True, fill=SHADE, rule=LINE)
HEADER = Text(bold=True, colour="#FFFFFF", fill=BRAND)
_TITLE = Text(bold=True, size=16, colour="#FFFFFF", fill=NAVY)
_SUBTITLE = Text(colour=LINE, fill=NAVY, rule=SIGNAL)


class Book:
    """The workbook being written, with one format per distinct look."""

    def __init__(self, stream: Any) -> None:
        self.file = xlsxwriter.Workbook(stream, {"in_memory": True})
        self._formats: dict[tuple[tuple[str, Any], ...], Any] = {}

    def format(self, **properties: Any) -> Any:
        key = tuple(sorted(properties.items()))
        if key not in self._formats:
            base = {"font_name": FONT, "font_size": 10, "valign": "vcenter"}
            self._formats[key] = self.file.add_format({**base, **properties})
        return self._formats[key]

    def sheet(self, name: str, *, tab: str = BRAND) -> "Sheet":
        return Sheet(self, name, tab)

    def close(self) -> None:
        self.file.close()


class Sheet:
    def __init__(self, book: Book, name: str, tab: str) -> None:
        self.book = book
        self.name = name
        self.raw = book.file.add_worksheet(name)
        self.raw.hide_gridlines(2)
        self.raw.set_tab_color(tab)
        self.raw.set_landscape()
        self.raw.set_paper(9)  # A4
        self.raw.fit_to_pages(1, 0)
        self.raw.set_default_row(ROW_HEIGHT)

    def title(self, title: str, subtitle: str) -> None:
        """The dark band at the top, across the whole sheet."""
        band = self.book.format(bg_color=NAVY)
        self.raw.set_row(0, 32, band)
        self.raw.set_row(1, 22, self.book.format(bg_color=NAVY, bottom=2, bottom_color=SIGNAL))
        self.text(0, 0, title, _TITLE)
        self.text(1, 0, subtitle, _SUBTITLE)

    def header(
        self, row: int, col: int, names: Sequence[str], *, fill: str = BRAND, right: bool = True
    ) -> list[Cell]:
        """Column headings from ``col`` on."""
        look = replace(HEADER, fill=fill, right=right)
        self.raw.set_row(row, 20)
        return [self.text(row, col + i, name, look) for i, name in enumerate(names)]

    def fit(self, row: int, texts: Sequence[tuple[str, int]]) -> None:
        """Make the row tall enough for wrapped ``(text, column width)`` cells.

        Spreadsheets do not agree on resizing rows when a file is opened, so it is set here.
        """
        lines = max(-(-len(text) // width) for text, width in texts)
        self.raw.set_row(row, max(ROW_HEIGHT, LINE_HEIGHT * lines + 5))

    def text(self, row: int, col: int, value: str, look: Text = PLAIN) -> Cell:
        properties: dict[str, Any] = {
            "bold": look.bold,
            "font_size": look.size,
            "font_color": look.colour,
        }
        if look.fill:
            properties["bg_color"] = look.fill
        if look.wrap:
            properties["text_wrap"] = True
        if look.indent:
            properties |= {"indent": 1, "align": "left"}
        if look.right:
            properties["align"] = "right"
        if look.rule:
            properties |= {"bottom": 2 if look.rule == SIGNAL else 1, "bottom_color": look.rule}
        self.raw.write_string(row, col, value, self.book.format(**properties))
        return Cell(self.name, row, col, value)

    def number(
        self,
        row: int,
        col: int,
        value: Decimal,
        look: Look = Look.AMOUNT,
        *,
        ink: Ink = Ink.INPUT,
        bold: bool = False,
    ) -> Cell:
        """A typed-in number; ``ink`` says whether it is an assumption, a figure or a record."""
        self.raw.write_number(row, col, float(value), self._number_format(look, ink, bold))
        return Cell(self.name, row, col, value)

    def blank(self, row: int, col: int, *, bold: bool = False) -> None:
        """A cell without a value that keeps the lines of its table."""
        self.raw.write_blank(row, col, None, self._number_format(Look.AMOUNT, Ink.FORMULA, bold))

    def formula(
        self, row: int, col: int, item: Operand, look: Look = Look.AMOUNT, *, bold: bool = False
    ) -> Cell:
        e = expr(item)
        fmt = self._number_format(look, Ink.FORMULA, bold)
        value = float(e.value) if isinstance(e.value, Decimal) else e.value
        self.raw.write_formula(row, col, f"={e.text(self.name)}", fmt, value)
        return Cell(self.name, row, col, e.value)

    def put(
        self,
        row: int,
        col: int,
        item: Expr | Cell | Decimal,
        look: Look = Look.AMOUNT,
        *,
        typed: Ink = Ink.INPUT,
        bold: bool = False,
    ) -> Cell:
        """A number is written in the ``typed`` ink; anything built from cells is a formula."""
        if isinstance(item, Decimal):
            return self.number(row, col, item, look, ink=typed, bold=bold)
        return self.formula(row, col, item, look, bold=bold)

    def _number_format(self, look: Look, ink: Ink, bold: bool) -> Any:
        properties: dict[str, Any] = {
            "num_format": look.value,
            "font_color": ink.value,
            "bold": bold,
            "align": "right",
            "bottom": 1,
            "bottom_color": LINE if bold else HAIRLINE,
        }
        if bold:
            properties["bg_color"] = SHADE
        if ink is Ink.INPUT:
            properties |= {"bg_color": MINT, "border": 1, "border_color": MINT_LINE}
            del properties["bottom"], properties["bottom_color"]
        return self.book.format(**properties)

    def mark(self, area: tuple[int, int, int, int], *, good: str | int, bad: str | int) -> None:
        """Green for cells equal to ``good`` and red for ``bad``, as the model recalculates."""
        for value, colour, fill in ((good, GOOD, GOOD_FILL), (bad, BAD, BAD_FILL)):
            wanted = f'"{value}"' if isinstance(value, str) else value
            look = self.book.file.add_format({"font_color": colour, "bg_color": fill})
            rule = {"type": "cell", "criteria": "==", "value": wanted, "format": look}
            self.raw.conditional_format(*area, rule)

    def mark_negative(self, area: tuple[int, int, int, int]) -> None:
        look = self.book.file.add_format({"font_color": BAD})
        rule = {"type": "cell", "criteria": "<", "value": 0, "format": look}
        self.raw.conditional_format(*area, rule)
