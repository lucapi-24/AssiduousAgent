"""Golden test: historicals from the real Senus FY2026 annual report extraction (Gemini)."""

from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from agents.facts import FactRecord, annual_year_ends, load_report, to_figures
from agents.historicals import NoAnnualFiguresError, build_stage, payload, stage_output
from agents.ingestion.schemas import CanonicalKey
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
