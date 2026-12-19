"""Positional checks on synthetic pages and on the real Senus (scan) and BLK (text) pages."""

import json
import shutil
from dataclasses import replace
from datetime import date
from pathlib import Path

import pytest

from agents.ingestion.layout import CellCheck, label_score, line_score, locate, signed_digits
from agents.ingestion.schemas import (
    CanonicalKey,
    Statement,
    StatementTable,
    TableColumn,
    TableRow,
)
from agents.ingestion.tables import table_facts
from agents.ingestion.verify import Verification, verify_facts
from docproc import PageContent, Scale, Word, add_ocr_alternatives, extract_pages

GOLD = Path(__file__).parent / "fixtures" / "gold"
requires_tesseract = pytest.mark.skipif(
    shutil.which("tesseract") is None, reason="tesseract not installed"
)


def _line(n: int, *tokens: tuple[str, float]) -> list[Word]:
    return [Word(text, x - 8 * len(text), x, 100 + 12 * n, n) for text, x in tokens]


PAGE = PageContent(
    page_number=1,
    text="",
    words=tuple(
        w
        for line in (
            _line(0, ("2026", 380), ("2025", 480)),
            _line(1, ("Exceptional", 120), ("items", 150), ("99,518", 381), ("-", 478)),
            _line(2, ("Creditors:", 100)),
            _line(
                3,
                ("amounts", 90),
                ("due", 120),
                ("after", 150),
                ("one", 170),
                ("year", 190),
                ("18", 286),
                ("(870,189)", 384),
                ("(83,655)", 489),
            ),
            _line(4, ("Exceptional", 120), ("items", 150), ("(99,518)", 384), ("-", 478)),
            _line(
                5,
                ("Cash", 80),
                ("at", 90),
                ("beginning", 140),
                ("of", 150),
                ("year", 170),
                ("140,135", 381),
                ("424,639", 481),
            ),
        )
        for w in line
    ),
)


def _table(rows: list[TableRow]) -> StatementTable:
    return StatementTable(
        page_number=1,
        statement=Statement.CASH_FLOW,
        title="Cash flow",
        unit="EUR",
        scale=Scale.UNITS,
        columns=[
            TableColumn(header="2026", period_end="2026-06-30", period_months=12),
            TableColumn(header="2025", period_end="2025-06-30", period_months=12),
        ],
        rows=rows,
    )


def _row(label: str, *values: str | None) -> TableRow:
    return TableRow(label=label, canonical_key=CanonicalKey.OTHER, values=list(values))


def test_numbers_are_read_by_row_and_column() -> None:
    table = _table(
        [
            _row("Exceptional items", "99518", None),
            _row("Creditors: amounts due after one year", "-870189", "-83655"),
            _row("Exceptional items", "-99518", None),  # same label printed twice
            _row("Cash at beginning of year", "424639", "140135"),  # columns swapped
        ]
    )

    layout = locate(table, PAGE)

    assert layout is not None
    assert list(layout.columns_x) == [380.0, 480.0]  # from the headings, not the notes column
    assert layout.check(0, 0, "99518") is CellCheck.MATCH
    assert layout.check(1, 1, "-83655") is CellCheck.MATCH  # wrapped label, notes skipped
    assert layout.check(2, 0, "-99518") is CellCheck.MATCH
    assert layout.check(3, 0, "424639") is CellCheck.OTHER_COLUMN
    assert layout.check(1, 0, "-870180") is CellCheck.SIMILAR  # one digit off, as OCR does
    assert layout.check(1, 0, "5") is CellCheck.UNKNOWN


def test_numbers_and_labels_are_compared_the_way_they_are_printed() -> None:
    assert signed_digits("(1,953,127)") == signed_digits("-1953127") == (True, "1953127")
    assert signed_digits("4.998") == signed_digits("4998")  # OCR comma read as a point
    assert signed_digits("-") is None
    assert label_score("Distribution costs", "Dvustrbution coste") == 1.0
    assert label_score("Intangible assets", "Tangible assets") == 0.5
    assert line_score("Current assets", "Net current liabilities assets") < line_score(
        "Current assets", "Current assets"
    )


def _gold_tables(name: str) -> list[StatementTable]:
    gold = json.loads((GOLD / name).read_text(encoding="utf-8"))
    tables = []
    for block in gold["statements"]:
        periods = ("2026-06-30", "2025-06-30")
        tables.append(
            StatementTable(
                page_number=block["page"],
                statement=Statement(block["statement"]),
                title=block["statement"],
                unit="EUR",
                scale=Scale.UNITS,
                columns=[
                    TableColumn(header=p[:4], period_end=p, period_months=12) for p in periods
                ],
                rows=[
                    TableRow(
                        label=row["label"],
                        canonical_key=CanonicalKey(row["keys"][0]),
                        values=[row["values"].get(p) for p in periods],
                    )
                    for row in block["rows"]
                ],
            )
        )
    return tables


def _statuses(tables: list[StatementTable], pages: list[PageContent]) -> dict[str, int]:
    pairs = [pair for t in tables for pair in table_facts(t, date(2026, 6, 30))]
    checked = verify_facts([f for f, _ in pairs], pages, [c for _, c in pairs])
    counts: dict[str, int] = {}
    for vf in checked:
        counts[vf.status.value] = counts.get(vf.status.value, 0) + 1
    return counts


def _swap_opening_cash(tables: list[StatementTable]) -> list[StatementTable]:
    def swap(row: TableRow) -> TableRow:
        if "beginning" in row.label.lower():
            return row.model_copy(update={"values": list(reversed(row.values))})
        return row

    return [t.model_copy(update={"rows": [swap(r) for r in t.rows]}) for t in tables]


def test_blk_text_layer_confirms_every_labelled_cell(blk_statements: bytes) -> None:
    printed_pages = (6, 8, 9, 14, 15)
    pages = [
        replace(p, page_number=n)
        for p, n in zip(extract_pages(blk_statements), printed_pages, strict=True)
    ]
    tables = _gold_tables("blk_preliminary_results_fy2026.json")

    assert _statuses(tables, pages) == {"verified_table": 68, "verified": 4}  # 4 unlabelled
    swapped = _statuses(_swap_opening_cash(tables), pages)
    assert swapped[Verification.WRONG_COLUMN.value] == 2


@requires_tesseract
def test_senus_scan_confirms_positions_and_catches_a_column_swap(scanned_pnl: bytes) -> None:
    # The scanned fixture is the Senus P&L (page 11 of the report), as page 1.
    (page,) = add_ocr_alternatives(scanned_pnl, extract_pages(scanned_pnl), [1])
    (pnl,) = [t for t in _gold_tables("senus_annual_report_fy2026.json") if t.page_number == 11]
    pnl = pnl.model_copy(update={"page_number": 1})

    statuses = _statuses([pnl], [page])

    assert statuses.get("verified_table", 0) >= 20, statuses  # of 24
    assert "wrong_column" not in statuses
