from datetime import date

import pytest

from agents.ingestion.schemas import (
    CanonicalKey,
    FactKind,
    Statement,
    StatementTable,
    TableColumn,
    TableRow,
)
from agents.ingestion.tables import ColumnPeriod, column_period, table_facts
from docproc import Scale

FY26 = date(2026, 6, 30)


@pytest.mark.parametrize(
    ("header", "model_end", "expected"),
    [
        ("2026", "2026-06-30", date(2026, 6, 30)),  # model and heading agree
        ("2025", "2024-06-30", date(2025, 6, 30)),  # model off by a year: heading wins
        ("2025", None, date(2025, 6, 30)),  # no model date: document's year end
        ("31 December 2025", "2025-06-30", date(2025, 12, 31)),  # full printed date wins
        ("6 months to 31 Dec 2025", None, date(2025, 12, 31)),
        ("FY25", None, date(2025, 6, 30)),
        ("Unaudited", "2025-12-31", date(2025, 12, 31)),  # no year printed: model's date
    ],
)
def test_column_dates_follow_the_printed_heading(
    header: str, model_end: str | None, expected: date
) -> None:
    period = column_period(
        header, model_end, 12, statement=Statement.INCOME_STATEMENT, document_period_end=FY26
    )
    assert period == ColumnPeriod(expected, 12)


def test_balance_sheet_columns_are_balances() -> None:
    period = column_period(
        "2026", "2026-06-30", 12, statement=Statement.BALANCE_SHEET, document_period_end=FY26
    )
    assert period.period_months == 0


def _table(statement: Statement, rows: list[TableRow]) -> StatementTable:
    return StatementTable(
        page_number=17,
        statement=statement,
        title="Cash flow",
        unit="EUR",
        scale=Scale.UNITS,
        columns=[
            TableColumn(header="2026", period_end="2026-06-30", period_months=12),
            # The model dates this column by its start: code takes the printed year.
            TableColumn(header="2025", period_end="2024-06-30", period_months=12),
        ],
        rows=rows,
    )


def test_every_value_takes_its_column_date_and_dashes_are_skipped() -> None:
    table = _table(
        Statement.CASH_FLOW,
        [
            TableRow(
                label="Cash at beginning of financial year",
                canonical_key=CanonicalKey.OPENING_CASH,
                values=["140135", "424639"],
            ),
            TableRow(
                label="Exceptional items",
                canonical_key=CanonicalKey.EXCEPTIONAL_ITEMS,
                values=["99518", "-"],
            ),
        ],
    )

    facts = table_facts(table, FY26)

    dated = [(f.label, f.period_end, f.value) for f, _ in facts]
    assert dated == [
        ("Cash at beginning of financial year", "2026-06-30", "140135"),
        ("Cash at beginning of financial year", "2025-06-30", "424639"),
        ("Exceptional items", "2026-06-30", "99518"),
    ]
    assert [(c.row, c.column) for _, c in facts] == [(0, 0), (0, 1), (1, 0)]
    assert all(f.kind is FactKind.LINE_ITEM for f, _ in facts)


def test_breakdowns_never_stand_in_for_statement_totals() -> None:
    table = _table(
        Statement.NONE,
        [
            TableRow(
                label="Corporate sales", canonical_key=CanonicalKey.REVENUE, values=["1", "2"]
            ),
            TableRow(
                label="Customers", canonical_key=CanonicalKey.CUSTOMER_COUNT, values=["9", None]
            ),
        ],
    )

    facts = [f for f, _ in table_facts(table, FY26)]

    assert {(f.label, f.canonical_key, f.kind) for f in facts} == {
        ("Corporate sales", CanonicalKey.OTHER, FactKind.KPI),
        ("Customers", CanonicalKey.CUSTOMER_COUNT, FactKind.KPI),
    }


def test_balance_sheet_notes_keep_liability_keys_and_are_balances() -> None:
    table = _table(
        Statement.BALANCE_SHEET_NOTE,
        [
            TableRow(
                label="Trade creditors",
                canonical_key=CanonicalKey.TRADE_PAYABLES,
                values=["100155", "55246"],
            ),
            TableRow(
                label="Bank loan",
                canonical_key=CanonicalKey.BORROWINGS_NON_CURRENT,
                values=["71993", "83655"],
            ),
            TableRow(
                label="Group operating loss",
                canonical_key=CanonicalKey.OPERATING_PROFIT,
                values=["1", "2"],
            ),
        ],
    )
    table = table.model_copy(update={"title": "17. Creditors"})

    facts = [f for f, _ in table_facts(table, FY26)]

    keys = {(f.label, f.canonical_key) for f in facts}
    assert ("Trade creditors", CanonicalKey.TRADE_PAYABLES) in keys
    assert ("Bank loan", CanonicalKey.BORROWINGS_NON_CURRENT) in keys
    # Only liability parts survive a note; the rest can never stand in for a statement line.
    assert ("Group operating loss", CanonicalKey.OTHER) in keys
    assert all(
        f.kind is FactKind.LINE_ITEM
        and f.statement is Statement.BALANCE_SHEET_NOTE
        and f.period_months == 0
        for f in facts
    )
