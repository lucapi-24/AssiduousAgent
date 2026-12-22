"""Spreadsheet formulas that carry their own value.

Every formula of the workbook is built from these objects, so its Excel text and its result
come from the same expression. That gives two things: the file opens with numbers already in it
(Excel's protected view and most previewers do not calculate), and code can compare the
workbook's model with the approved plan before anyone downloads it.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from decimal import Decimal

from xlsxwriter.utility import xl_rowcol_to_cell

Value = Decimal | str
Number = Decimal | int

_ATOM, _POWER, _PRODUCT, _SUM = 4, 3, 2, 1


@dataclass(frozen=True, slots=True)
class Cell:
    """A cell already placed in the workbook."""

    sheet: str
    row: int
    col: int
    value: Value

    def ref(self, sheet: str) -> str:
        """Its address as written in a formula on ``sheet``."""
        address = xl_rowcol_to_cell(self.row, self.col)
        return address if sheet == self.sheet else f"'{self.sheet}'!{address}"


@dataclass(frozen=True, slots=True)
class Expr:
    parts: tuple[str | Cell, ...]
    value: Value
    precedence: int = _ATOM

    def text(self, sheet: str) -> str:
        return "".join(p if isinstance(p, str) else p.ref(sheet) for p in self.parts)

    @property
    def number(self) -> Decimal:
        if isinstance(self.value, str):
            msg = f"{self.value!r} is not a number"
            raise TypeError(msg)
        return self.value

    def _within(self, precedence: int) -> tuple[str | Cell, ...]:
        return self.parts if self.precedence >= precedence else ("(", *self.parts, ")")

    def __add__(self, other: Operand) -> Expr:
        o = expr(other)
        return Expr((*self._within(_SUM), "+", *o._within(_SUM)), self.number + o.number, _SUM)

    def __sub__(self, other: Operand) -> Expr:
        o = expr(other)
        return Expr((*self._within(_SUM), "-", *o._within(_PRODUCT)), self.number - o.number, _SUM)

    def __mul__(self, other: Operand) -> Expr:
        o = expr(other)
        parts = (*self._within(_PRODUCT), "*", *o._within(_PRODUCT))
        return Expr(parts, self.number * o.number, _PRODUCT)

    def __truediv__(self, other: Operand) -> Expr:
        o = expr(other)
        parts = (*self._within(_PRODUCT), "/", *o._within(_POWER))
        return Expr(parts, self.number / o.number, _PRODUCT)

    def __pow__(self, other: Operand) -> Expr:
        o = expr(other)
        value = self.number**o.number if self.number > 0 else Decimal(0)
        return Expr((*self._within(_ATOM), "^", *o._within(_ATOM)), value, _POWER)

    def __neg__(self) -> Expr:
        return Expr(("-", *self._within(_PRODUCT)), -self.number, _SUM)


Operand = Expr | Cell | Number


def expr(item: Operand) -> Expr:
    if isinstance(item, Expr):
        return item
    if isinstance(item, Cell):
        return Expr((item,), item.value)
    value = Decimal(item)
    return Expr((f"{value:f}",), value, _ATOM if value >= 0 else _SUM)


def text(value: str) -> Expr:
    escaped = value.replace('"', '""')
    return Expr((f'"{escaped}"',), value)


@dataclass(frozen=True, slots=True)
class Condition:
    parts: tuple[str | Cell, ...]
    holds: bool


def less(a: Operand, b: Operand) -> Condition:
    left, right = expr(a), expr(b)
    return Condition((*left.parts, "<", *right.parts), left.number < right.number)


def equal(a: Operand, b: Operand) -> Condition:
    left, right = expr(a), expr(b)
    return Condition((*left.parts, "=", *right.parts), left.value == right.value)


def _call(name: str, arguments: Iterable[tuple[str | Cell, ...]]) -> tuple[str | Cell, ...]:
    parts: list[str | Cell] = [f"{name}("]
    for i, argument in enumerate(arguments):
        if i:
            parts.append(",")
        parts += argument
    return (*parts, ")")


def _joined(name: str, conditions: Sequence[Condition], holds: bool) -> Condition:
    return Condition(_call(name, (c.parts for c in conditions)), holds)


def both(*conditions: Condition) -> Condition:
    return _joined("AND", conditions, all(c.holds for c in conditions))


def either(*conditions: Condition) -> Condition:
    return _joined("OR", conditions, any(c.holds for c in conditions))


def if_(condition: Condition, then: Operand, otherwise: Operand) -> Expr:
    a, b = expr(then), expr(otherwise)
    value = a.value if condition.holds else b.value
    return Expr(_call("IF", (condition.parts, a.parts, b.parts)), value)


def divide(numerator: Operand, denominator: Operand) -> Expr:
    """A ratio that is zero, not an error, when the denominator is."""
    n, d = expr(numerator), expr(denominator)
    ratio = (*n._within(_PRODUCT), "/", *d._within(_POWER))
    parts = _call("IF", ((*d.parts, "=0"), ("0",), ratio))
    return Expr(parts, n.number / d.number if d.number else Decimal(0))


def smallest(*items: Operand) -> Expr:
    found = [expr(i) for i in items]
    return Expr(_call("MIN", (e.parts for e in found)), min(e.number for e in found))


def largest(*items: Operand) -> Expr:
    found = [expr(i) for i in items]
    return Expr(_call("MAX", (e.parts for e in found)), max(e.number for e in found))


def absolute(item: Operand) -> Expr:
    e = expr(item)
    return Expr(_call("ABS", (e.parts,)), abs(e.number))


def rounded(item: Operand) -> Expr:
    """To the unit."""
    e = expr(item)
    return Expr(_call("ROUND", (e.parts, ("0",))), e.number.quantize(Decimal(1)))


def choose(index: Cell, options: Sequence[Cell]) -> Expr:
    """The option at the (1-based) position held by ``index``."""
    position = int(expr(index).number)
    parts = _call("CHOOSE", ((index,), *((o,) for o in options)))
    return Expr(parts, options[position - 1].value)


# --- Ranges ----------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Range:
    """Adjacent cells of one row or one column."""

    cells: tuple[Cell, ...]

    @property
    def parts(self) -> tuple[str | Cell, ...]:
        # Only the first address names the sheet: 'Base'!D5:H5.
        last = self.cells[-1]
        return (self.cells[0], ":", xl_rowcol_to_cell(last.row, last.col))

    @property
    def numbers(self) -> list[Decimal]:
        return [expr(c).number for c in self.cells]


def total(*ranges: Range) -> Expr:
    value = sum((n for r in ranges for n in r.numbers), Decimal(0))
    return Expr(_call("SUM", (r.parts for r in ranges)), value)


def highest(*ranges: Range) -> Expr:
    return Expr(_call("MAX", (r.parts for r in ranges)), max(n for r in ranges for n in r.numbers))


def lowest(*ranges: Range) -> Expr:
    return Expr(_call("MIN", (r.parts for r in ranges)), min(n for r in ranges for n in r.numbers))


def label_of_first(labels: Range, flags: Range) -> Expr:
    """The label over the first flag equal to 1 (one flag must be: test the last one first)."""
    match = _call("MATCH", (("1",), flags.parts, ("0",)))
    parts = _call("INDEX", (labels.parts, match))
    found = next((c.value for c, n in zip(labels.cells, flags.numbers, strict=True) if n == 1), "")
    return Expr(parts, found)


def position_of(item: Cell, options: Range) -> Expr:
    """1-based position of ``item`` among ``options``."""
    values = [c.value for c in options.cells]
    parts = _call("MATCH", ((item,), options.parts, ("0",)))
    return Expr(parts, Decimal(values.index(item.value) + 1))
