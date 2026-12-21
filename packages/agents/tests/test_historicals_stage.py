"""Golden test: historicals from the real Senus FY2026 annual report extraction (Gemini)."""

import uuid
from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from agents.facts import FactRecord, annual_year_ends, load_report, to_figures
from agents.historicals import NoAnnualFiguresError, build_stage, payload, stage_output
from agents.ingestion.schemas import CanonicalKey, Statement
from fin_engine import Line, Origin, Override, Severity

REPORT = Path(__file__).parent / "fixtures" / "senus_annual_report_fy2026.json"


@pytest.fixture(scope="module")
def records() -> list[FactRecord]:
    return load_report(REPORT)


def test_ids_are_stable(records: list[FactRecord]) -> None:
    assert [r.id for r in load_report(REPORT)] == [r.id for r in records]


def test_only_annual_statement_figures_are_used(records: list[FactRecord]) -> None:
    assert annual_year_ends(records) == [date(2025, 6, 30), date(2026, 6, 30)]
    figures = to_figures(records)
    assert figures
    assert all(f.period_end in {date(2025, 6, 30), date(2026, 6, 30)} for f in figures)
    # Working-capital movements in the cash flow are not balance sheet lines.
    movements = {str(r.id) for r in records if r.fact.label == "Movement in creditors"}
    assert not movements & {f.source for f in figures}


def test_senus_statements_tie_and_balance(records: list[FactRecord]) -> None:
    result = build_stage(records)
    h = result.historicals
    assert [y.label for y in h.years] == ["FY2024", "FY2025", "FY2026"]
    assert h.passed, [c.detail for c in h.checks if not c.passed]
    assert {"balance_sheet_balances", "cash_reconciles", "cash_matches_balance_sheet"} <= {
        c.name for c in h.checks
    }
    fy26 = h.year("FY2026")
    assert fy26.complete
    assert fy26.get(Line.REVENUE) == Decimal(998002)
    assert fy26.get(Line.OPERATING_PROFIT) == Decimal(-940655)  # after exceptional items
    assert fy26.get(Line.CASH_FROM_OPERATIONS) == Decimal(1450291)  # net of interest paid
    assert fy26.get(Line.DEPRECIATION_AMORTISATION) == Decimal(182264)  # from the cash flow
    assert fy26.get(Line.OTHER_PAYABLES) == Decimal(2823316)  # both creditor lines
    assert fy26.lines[Line.OTHER_LIABILITIES].origin is Origin.PLUG  # provisions of 99
    assert result.currency == "EUR"


def test_missing_year_is_reported_not_invented(records: list[FactRecord]) -> None:
    h = build_stage(records).historicals
    fy24 = h.year("FY2024")
    assert set(fy24.lines) == {Line.CASH}  # carried from FY2025 opening cash
    assert not fy24.complete
    fy24_issues = [i for i in h.issues if i.period == "FY2024"]
    assert [i.severity for i in fy24_issues] == [Severity.WARNING]
    assert "No statements for FY2024" in fy24_issues[0].message


def test_output_cites_documents_and_serialises(records: list[FactRecord]) -> None:
    result = build_stage(records)
    out = stage_output(result, records)
    assert out.citations
    assert all(c.page for c in out.citations)
    assert any("FY2024" in w for w in out.warnings)
    body = payload(result)
    assert body["kpis"]["FY2026"]["revenue_growth"].startswith("0.192")
    assert body["years"][2]["lines"][0] == {
        "line": "revenue",
        "statement": "income_statement",
        "amount": "998002",
        "origin": "reported",
        "sources": body["years"][2]["lines"][0]["sources"],
        "note": "",
    }


def test_override_is_applied_and_checked(records: list[FactRecord]) -> None:
    overrides = {
        (Line.CASH, date(2024, 6, 30)): Override(Decimal(424639), "per FY24 accounts", "cfo")
    }
    h = build_stage(records, overrides=overrides).historicals
    assert h.year("FY2024").lines[Line.CASH].origin is Origin.OVERRIDE
    assert h.passed  # the override agrees with the FY2025 opening cash


def test_no_annual_figures_is_an_error(records: list[FactRecord]) -> None:
    narrative = [r for r in records if r.amount is None]
    with pytest.raises(NoAnnualFiguresError):
        build_stage(narrative)


def test_opening_cash_dated_at_the_start_of_the_year_is_moved_to_its_column(
    records: list[FactRecord],
) -> None:
    # Gemini sometimes dates "cash at beginning of year" by the balance date (30 June 2025 for
    # the FY2026 column). Unfixed, FY2025 fails cash_reconciles by its net change and FY2024
    # looks like a year with a half-extracted cash flow.
    def year_earlier(r: FactRecord) -> FactRecord:
        assert r.period_end is not None
        earlier = r.period_end.replace(year=r.period_end.year - 1).isoformat()
        return replace(r, fact=r.fact.model_copy(update={"period_end": earlier}))

    misdated = [
        year_earlier(r) if r.fact.canonical_key is CanonicalKey.OPENING_CASH else r for r in records
    ]

    h = build_stage(misdated).historicals

    assert h.passed, [c.detail for c in h.checks if not c.passed]
    assert h.year("FY2025").get(Line.OPENING_CASH) == Decimal(424639)
    assert [i.severity for i in h.issues if i.period == "FY2024"] == [Severity.WARNING]


def test_correctly_dated_opening_cash_is_left_alone(records: list[FactRecord]) -> None:
    opening = {f.period_end: f.amount for f in to_figures(records) if f.line is Line.OPENING_CASH}
    assert opening == {date(2025, 6, 30): Decimal(424639), date(2026, 6, 30): Decimal(140135)}


def _as_lumps_and_note(records: list[FactRecord]) -> list[FactRecord]:
    """The FY2026 report as extraction v3 reads it: the balance sheet's creditor rows as
    current / non-current lumps, and note 17-18 (page 27) breaking them down."""
    lumps = {
        "Creditors: amounts falling due within one year": CanonicalKey.CURRENT_LIABILITIES,
        "Creditors: amounts falling due after more than one year": (
            CanonicalKey.NON_CURRENT_LIABILITIES
        ),
    }
    out = [
        replace(r, fact=r.fact.model_copy(update={"canonical_key": lumps[r.fact.label]}))
        if r.fact.statement is Statement.BALANCE_SHEET and r.fact.label in lumps
        else r
        for r in records
    ]
    template = next(r for r in records if r.fact.statement is Statement.BALANCE_SHEET)
    note = [
        ("Amounts owed to credit institutions", CanonicalKey.BORROWINGS_CURRENT, 12456),
        ("Net obligations under finance leases", CanonicalKey.LEASE_LIABILITIES, 6132),
        ("Trade creditors", CanonicalKey.TRADE_PAYABLES, 100155),
        ("Taxation", CanonicalKey.OTHER_PAYABLES, 60083),
        (
            "Deferred and contingent acquisition consideration",
            CanonicalKey.DEFERRED_CONSIDERATION,
            1726362,
        ),
        ("Accruals", CanonicalKey.OTHER_PAYABLES, 47939),
        ("Bank loan", CanonicalKey.BORROWINGS_NON_CURRENT, 71993),
        ("Finance leases and hire purchase contracts", CanonicalKey.LEASE_LIABILITIES, 18272),
        ("Accrued expenditure", CanonicalKey.OTHER_PAYABLES, 779924),
    ]
    for i, (label, key, amount) in enumerate(note):
        fact = template.fact.model_copy(
            update={
                "statement": Statement.BALANCE_SHEET_NOTE,
                "canonical_key": key,
                "label": label,
                "period_end": "2026-06-30",
                "value": str(amount),
                "page_number": 27,
                "quote": f"{label} {amount:,}",
            }
        )
        out.append(replace(template, id=uuid.UUID(int=i + 1), fact=fact, amount=Decimal(amount)))
    return out


def test_creditors_note_breaks_down_the_balance_sheet_lumps(records: list[FactRecord]) -> None:
    h = build_stage(_as_lumps_and_note(records)).historicals

    assert h.passed, [c.detail for c in h.checks if not c.passed]
    fy26 = h.year("FY2026")
    assert fy26.get(Line.TRADE_PAYABLES) == Decimal(100155)
    assert fy26.get(Line.BORROWINGS_CURRENT) == Decimal(12456)
    assert fy26.get(Line.BORROWINGS_NON_CURRENT) == Decimal(71993)
    assert fy26.get(Line.LEASE_LIABILITIES) == Decimal(24404)
    assert fy26.get(Line.DEFERRED_CONSIDERATION) == Decimal(1726362)
    assert fy26.get(Line.OTHER_PAYABLES) == Decimal(887946)
    assert fy26.get(Line.CURRENT_LIABILITIES) == Decimal(1953127)  # shown, not added again
    assert fy26.get(Line.OTHER_LIABILITIES) == Decimal(99)  # provisions: the only gap left
    assert fy26.get(Line.TOTAL_LIABILITIES) == Decimal(2823415)
    # FY2025 has no note in this document: its lumps leave the whole total as "other".
    assert h.year("FY2025").lines[Line.OTHER_LIABILITIES].origin is Origin.PLUG


def test_a_note_never_adds_to_a_balance_sheet_that_itemises_liabilities(
    records: list[FactRecord],
) -> None:
    note = _as_lumps_and_note(records)
    face = next(r for r in note if r.fact.label == "Creditors: amounts falling due within one year")
    itemised = [
        *note,
        replace(
            face,
            id=uuid.UUID(int=99),
            fact=face.fact.model_copy(
                update={"canonical_key": CanonicalKey.TRADE_PAYABLES, "label": "Trade payables"}
            ),
            amount=Decimal(100155),
        ),
    ]
    figures = to_figures(itemised)
    from_note = {str(r.id) for r in itemised if r.fact.statement is Statement.BALANCE_SHEET_NOTE}
    assert not from_note & {f.source for f in figures}
