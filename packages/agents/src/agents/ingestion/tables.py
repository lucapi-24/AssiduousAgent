"""Financial tables copied by the model, turned into facts with dates decided in code.

The model copies a table as it is printed: column headings once, then each row's label and
its values in column order. Every value then takes the date of its column, so a row cannot
end up in the wrong year on its own (e.g. "cash at beginning of year" dated at the start of
the year). Column dates are cross-checked against the year printed in the heading.
"""

import logging
import re
from dataclasses import dataclass
from datetime import date

from agents.ingestion.schemas import (
    CanonicalKey,
    ExtractedFact,
    FactKind,
    Statement,
    StatementTable,
)

logger = logging.getLogger(__name__)

PRIMARY_STATEMENTS = frozenset(
    {Statement.INCOME_STATEMENT, Statement.BALANCE_SHEET, Statement.CASH_FLOW}
)
# Keys a balance sheet note may carry: the parts of liabilities that a balance sheet printing
# only "creditors due within / after one year" leaves out. Anything else in a note is "other".
NOTE_KEYS = frozenset(
    {
        CanonicalKey.TRADE_PAYABLES,
        CanonicalKey.OTHER_PAYABLES,
        CanonicalKey.BORROWINGS_CURRENT,
        CanonicalKey.BORROWINGS_NON_CURRENT,
        CanonicalKey.LEASE_LIABILITIES,
        CanonicalKey.DEFERRED_INCOME,
        CanonicalKey.DEFERRED_CONSIDERATION,
    }
)
KPI_KEYS = frozenset(
    {
        CanonicalKey.CUSTOMER_COUNT,
        CanonicalKey.HEADCOUNT,
        CanonicalKey.GROSS_MARGIN_PCT,
        CanonicalKey.REVENUE_GROWTH_PCT,
        CanonicalKey.RECURRING_REVENUE,
        CanonicalKey.VOLUME,
    }
)
_MONTHS = {
    m: i
    for i, names in enumerate(
        (
            ("jan", "january"),
            ("feb", "february"),
            ("mar", "march"),
            ("apr", "april"),
            ("may",),
            ("jun", "june"),
            ("jul", "july"),
            ("aug", "august"),
            ("sep", "sept", "september"),
            ("oct", "october"),
            ("nov", "november"),
            ("dec", "december"),
        ),
        start=1,
    )
    for m in names
}
_FULL_DATE = re.compile(r"(\d{1,2})(?:st|nd|rd|th)?\s+([a-z]+)\.?,?\s+((?:19|20)\d{2})", re.I)
_YEAR = re.compile(r"(?<!\d)((?:19|20)\d{2})(?!\d)")
_FY = re.compile(r"\bFY\s?'?(\d{2})\b", re.I)


@dataclass(frozen=True, slots=True)
class Cell:
    """Where a fact came from in its table, for the positional check in ``verify``."""

    table: StatementTable
    row: int
    column: int


@dataclass(frozen=True, slots=True)
class ColumnPeriod:
    period_end: date | None
    period_months: int | None


def _iso(value: str | None) -> date | None:
    try:
        return date.fromisoformat(value) if value else None
    except ValueError:
        return None


def _with_year(day: date, year: int) -> date:
    try:
        return day.replace(year=year)
    except ValueError:  # 29 February
        return day.replace(year=year, day=28)


def _header_date(header: str) -> date | None:
    match = _FULL_DATE.search(header)
    if match and match[2].lower() in _MONTHS:
        try:
            return date(int(match[3]), _MONTHS[match[2].lower()], int(match[1]))
        except ValueError:
            return None
    return None


def _header_year(header: str) -> int | None:
    years = _YEAR.findall(header)
    if years:
        return int(years[-1])
    fy = _FY.search(header)
    return 2000 + int(fy[1]) if fy else None


def column_period(
    header: str,
    model_end: str | None,
    model_months: int | None,
    *,
    statement: Statement,
    document_period_end: date | None,
) -> ColumnPeriod:
    """The column's date: a full date in the heading wins, then the model's date if its year
    agrees with the heading, then the heading's year on the model's (or document's) day."""
    at_a_date = statement in {Statement.BALANCE_SHEET, Statement.BALANCE_SHEET_NOTE}
    months = 0 if at_a_date else model_months
    printed = _header_date(header)
    if printed is not None:
        return ColumnPeriod(printed, months)
    model = _iso(model_end)
    year = _header_year(header)
    if year is None or (model is not None and model.year == year):
        return ColumnPeriod(model, months)
    anchor = model or document_period_end
    if anchor is None:
        return ColumnPeriod(None, months)
    if model is not None:
        logger.warning(
            "Column %r: model dated it %s; using the printed year %d", header, model, year
        )
    return ColumnPeriod(_with_year(anchor, year), months)


def table_facts(
    table: StatementTable, document_period_end: date | None
) -> list[tuple[ExtractedFact, Cell]]:
    """One fact per non-empty cell, dated by its column."""
    periods = [
        column_period(
            c.header,
            c.period_end,
            c.period_months,
            statement=table.statement,
            document_period_end=document_period_end,
        )
        for c in table.columns
    ]
    primary = table.statement in PRIMARY_STATEMENTS
    note = table.statement is Statement.BALANCE_SHEET_NOTE
    line_items = primary or note
    facts: list[tuple[ExtractedFact, Cell]] = []
    for r, row in enumerate(table.rows):
        if len(row.values) != len(periods):
            logger.warning(
                "Page %d, %r: %d values for %d columns; extra values ignored",
                table.page_number,
                row.label,
                len(row.values),
                len(periods),
            )
        key = row.canonical_key
        if note and key not in NOTE_KEYS:
            key = CanonicalKey.OTHER  # e.g. maturity analyses, which repeat the same debt
        elif not line_items and key not in KPI_KEYS:
            key = CanonicalKey.OTHER  # breakdowns in the notes never stand in for totals
        printed_row = " ".join(v if v is not None else "-" for v in row.values)
        for c, (value, period) in enumerate(zip(row.values, periods, strict=False)):
            if value is None or not value.strip() or value.strip() in {"-", "\u2013", "\u2014"}:
                continue
            fact = ExtractedFact(
                kind=FactKind.LINE_ITEM if line_items else FactKind.KPI,
                statement=table.statement if line_items else Statement.NONE,
                canonical_key=key,
                label=row.label,
                period_end=period.period_end.isoformat() if period.period_end else None,
                period_months=period.period_months,
                value=value.strip(),
                unit=table.unit,
                scale=table.scale,
                page_number=table.page_number,
                quote=f"{row.label} {printed_row}".strip(),
                text=None,
            )
            facts.append((fact, Cell(table, r, c)))
    return facts
