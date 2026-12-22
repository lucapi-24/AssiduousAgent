"""Writes cells with the workbook's conventions: one font, and a colour that says what a cell is.

Blue is a number someone typed (change it), black a formula, green a link to another sheet.
Text always goes through ``write_string``: company names, document quotes and reasons come from
uploads and people, and must never be read as a formula.
"""

from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum
from typing import Any

import xlsxwriter

from agents.workbook.expr import Cell, Expr, Operand, expr
from fin_engine import Unit

FONT = "Arial"
NAVY, BRAND, SOFT, LINE, MUTED = "#121926", "#154E76", "#E6EEF5", "#CDD5DF", "#4B5565"
INPUT_FILL = "#FFF9DB"


class Ink(StrEnum):
    INPUT = "#0000FF"
    FORMULA = "#000000"
    LINK = "#008000"
    RECORD = "#4B5565"  # a figure kept for comparison, not meant to be changed


class Look(StrEnum):
    AMOUNT = '#,##0;(#,##0);"-"'
    PERCENT = '0.0%;(0.0%);"-"'
    DAYS = '0" days";(0" days");"-"'
    MONTHS = '0.0" months"'
    FACTOR = '0.0000;(0.0000);"-"'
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


PLAIN = Text()
TITLE = Text(bold=True, size=16)
NOTE = Text(colour=MUTED)
WRAPPED = Text(wrap=True)
ASIDE = Text(wrap=True, indent=True)  # words right after a column of numbers
HEADER = Text(bold=True, colour="#FFFFFF", fill=BRAND)
HEADER_RIGHT = Text(bold=True, colour="#FFFFFF", fill=BRAND, right=True)
SECTION = Text(bold=True, colour=BRAND, fill=SOFT)
SUBTOTAL = Text(bold=True)


class Book:
    """The workbook being written, with one format per distinct look."""

    def __init__(self, stream: Any) -> None:
        self.file = xlsxwriter.Workbook(stream, {"in_memory": True})
        self._formats: dict[tuple[tuple[str, Any], ...], Any] = {}

    def format(self, **properties: Any) -> Any:
        key = tuple(sorted(properties.items()))
        if key not in self._formats:
            base = {"font_name": FONT, "font_size": 10, "valign": "top"}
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
        self.raw.write_string(row, col, value, self.book.format(**properties))
        return Cell(self.name, row, col, value)

    def band(self, row: int, last_col: int, value: str, look: Text = SECTION) -> None:
        """A heading that runs across the table."""
        self.text(row, 0, value, look)
        for col in range(1, last_col + 1):
            self.text(row, col, "", look)

    def number(
        self, row: int, col: int, value: Decimal, look: Look = Look.AMOUNT, *, bold: bool = False
    ) -> Cell:
        """A typed-in number: blue on a pale fill, meant to be changed."""
        fmt = self._number_format(look, Ink.INPUT, bold)
        self.raw.write_number(row, col, float(value), fmt)
        return Cell(self.name, row, col, value)

    def record(self, row: int, col: int, value: Decimal, look: Look = Look.AMOUNT) -> Cell:
        """A number kept for reference: the model does not read it."""
        fmt = self._number_format(look, Ink.RECORD, False)
        self.raw.write_number(row, col, float(value), fmt)
        return Cell(self.name, row, col, value)

    def formula(
        self, row: int, col: int, item: Operand, look: Look = Look.AMOUNT, *, bold: bool = False
    ) -> Cell:
        e = expr(item)
        link = len(e.parts) == 1 and isinstance(e.parts[0], Cell) and e.parts[0].sheet != self.name
        fmt = self._number_format(look, Ink.LINK if link else Ink.FORMULA, bold)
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
        bold: bool = False,
    ) -> Cell:
        """A typed number stays an input; anything built from cells is a formula."""
        if isinstance(item, Decimal):
            return self.number(row, col, item, look, bold=bold)
        return self.formula(row, col, item, look, bold=bold)

    def _number_format(self, look: Look, ink: Ink, bold: bool) -> Any:
        properties: dict[str, Any] = {
            "num_format": look.value,
            "font_color": ink.value,
            "bold": bold,
            "align": "right",
        }
        if ink is Ink.INPUT:
            properties["bg_color"] = INPUT_FILL
        if bold:
            properties |= {"top": 1, "top_color": LINE}
        return self.book.format(**properties)
