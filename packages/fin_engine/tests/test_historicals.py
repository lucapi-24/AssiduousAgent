from datetime import date
from decimal import Decimal

from fin_engine import (
    Figure,
    Line,
    Origin,
    Override,
    Severity,
    build_historicals,
    year_ends_back,
)

FY25, FY26 = date(2025, 6, 30), date(2026, 6, 30)


def fig(line: Line, amount: int, end: date = FY26, *, label: str = "", rank: int = 0) -> Figure:
    return Figure(line, end, Decimal(amount), f"{line}:{amount}:{label}", label, (rank,))


def pnl(end: date = FY26) -> list[Figure]:
    return [
        fig(Line.REVENUE, 1000, end),
        fig(Line.COST_OF_SALES, -300, end),
        fig(Line.GROSS_PROFIT, 700, end),
        fig(Line.ADMINISTRATIVE_EXPENSES, -500, end),
        fig(Line.OPERATING_PROFIT, 200, end),
        fig(Line.FINANCE_COSTS, -20, end),
        fig(Line.PROFIT_BEFORE_TAX, 180, end),
        fig(Line.TAX, -30, end),
        fig(Line.NET_INCOME, 150, end),
    ]


def balance_sheet(end: date = FY26, cash: int = 400) -> list[Figure]:
    return [
        fig(Line.PROPERTY_PLANT_EQUIPMENT, 600, end),
        fig(Line.CASH, cash, end),
        fig(Line.TOTAL_ASSETS, 600 + cash, end),
        fig(Line.TRADE_PAYABLES, 300, end),
        fig(Line.TOTAL_LIABILITIES, 300, end),
        fig(Line.SHARE_CAPITAL, 100, end),
        fig(Line.RETAINED_EARNINGS, 200 + cash, end),
        fig(Line.TOTAL_EQUITY, 300 + cash, end),
    ]


def cash_flow(end: date = FY26, opening: int = 250, closing: int = 400) -> list[Figure]:
    return [
        fig(Line.CASH_FROM_OPERATIONS, 300, end),
        fig(Line.CAPEX, -100, end),
        fig(Line.CASH_FROM_INVESTING, -100, end),
        fig(Line.CASH_FROM_FINANCING, closing - opening - 200, end),
        fig(Line.NET_CHANGE_IN_CASH, closing - opening, end),
        fig(Line.OPENING_CASH, opening, end),
        fig(Line.CLOSING_CASH, closing, end),
    ]


def test_complete_year_ties_and_balances() -> None:
    h = build_historicals([*pnl(), *balance_sheet(), *cash_flow()], [FY26])
    assert h.passed
    names = {c.name for c in h.checks}
    assert {"balance_sheet_balances", "cash_reconciles", "cash_matches_balance_sheet"} <= names
    year = h.years[0]
    assert year.complete
    assert year.get(Line.NET_INCOME) == Decimal(150)
    assert not [i for i in h.issues if i.severity is not Severity.INFO]


def test_costs_are_negative_whatever_the_printed_sign() -> None:
    figures = [fig(Line.REVENUE, 1000), fig(Line.COST_OF_SALES, 300), fig(Line.GROSS_PROFIT, 700)]
    year = build_historicals(figures, [FY26]).years[0]
    assert year.get(Line.COST_OF_SALES) == Decimal(-300)


def test_missing_part_is_derived_from_the_identity() -> None:
    figures = [fig(Line.REVENUE, 1000), fig(Line.GROSS_PROFIT, 700)]
    year = build_historicals(figures, [FY26]).years[0]
    cos = year.lines[Line.COST_OF_SALES]
    assert cos.amount == Decimal(-300)
    assert cos.origin is Origin.DERIVED
    assert set(cos.sources) == {f.source for f in figures}


def test_missing_subtotal_is_computed() -> None:
    figures = [fig(Line.REVENUE, 1000), fig(Line.COST_OF_SALES, -300)]
    year = build_historicals(figures, [FY26]).years[0]
    assert year.lines[Line.GROSS_PROFIT].amount == Decimal(700)
    assert year.lines[Line.GROSS_PROFIT].origin is Origin.COMPUTED


def test_unexplained_gap_becomes_a_visible_plug() -> None:
    figures = [
        fig(Line.TRADE_PAYABLES, 300),
        fig(Line.TOTAL_LIABILITIES, 399),
    ]
    h = build_historicals(figures, [FY26])
    plug = h.years[0].lines[Line.OTHER_LIABILITIES]
    assert plug.amount == Decimal(99)
    assert plug.origin is Origin.PLUG
    assert any(
        i.line is Line.OTHER_LIABILITIES and i.severity is Severity.WARNING for i in h.issues
    )


def test_unbalanced_balance_sheet_fails_the_check() -> None:
    figures = [
        fig(Line.TOTAL_ASSETS, 1000),
        fig(Line.TOTAL_LIABILITIES, 300),
        fig(Line.TOTAL_EQUITY, 600),
    ]
    h = build_historicals(figures, [FY26])
    failed = [c for c in h.checks if not c.passed]
    assert [c.name for c in failed] == ["balance_sheet_balances"]
    assert failed[0].difference == Decimal(100)
    assert any(i.severity is Severity.ERROR for i in h.issues)


def test_identity_picks_the_candidate_that_ties() -> None:
    # Two figures labelled operating profit: before and after exceptional items.
    figures = [
        fig(Line.GROSS_PROFIT, 700),
        fig(Line.ADMINISTRATIVE_EXPENSES, -500),
        fig(Line.EXCEPTIONAL_ITEMS, -50),
        fig(Line.OPERATING_PROFIT, 200, label="Operating profit"),
        fig(Line.OPERATING_PROFIT, 150, label="Profit before interest"),
    ]
    h = build_historicals(figures, [FY26])
    assert h.years[0].get(Line.OPERATING_PROFIT) == Decimal(150)
    assert h.passed


def test_cash_flow_subtotals_are_chosen_by_the_net_change_in_cash() -> None:
    # Senus FY2026: the extraction also tagged a component above each subtotal with the
    # subtotal's key. Only the real subtotals add up to the net decrease in cash.
    figures = [
        fig(Line.CASH_FROM_OPERATIONS, 1453768, label="Cash generated from operations"),
        fig(Line.CASH_FROM_OPERATIONS, 1450291, label="Net cash from operating activities"),
        fig(Line.CAPEX, -29082),
        fig(Line.CAPITALISED_DEVELOPMENT, -2565885),
        fig(Line.CASH_FROM_INVESTING, 12945, label="Receipts from sales of tangible assets"),
        fig(Line.CASH_FROM_INVESTING, -2582022, label="Net cash used in investment activities"),
        fig(Line.PROCEEDS_SHARE_ISSUE, 1130004),
        fig(Line.REPAYMENT_BORROWINGS, -9318),
        fig(Line.CASH_FROM_FINANCING, 6132, label="Capital element of hire purchase contracts"),
        fig(Line.CASH_FROM_FINANCING, 1126818, label="Net cash from financing activities"),
        fig(Line.NET_CHANGE_IN_CASH, -4913),
    ]
    h = build_historicals(figures, [FY26])
    year = h.years[0]
    assert year.get(Line.CASH_FROM_OPERATIONS) == Decimal(1450291)
    assert year.get(Line.CASH_FROM_INVESTING) == Decimal(-2582022)
    assert year.get(Line.CASH_FROM_FINANCING) == Decimal(1126818)
    # The components left out of the breakdown show up as the visible "other" lines.
    assert year.get(Line.OTHER_INVESTING) == Decimal(12945)
    assert year.get(Line.OTHER_FINANCING) == Decimal(6132)
    assert all(c.passed for c in h.checks if c.name == "net_change_in_cash_ties")
    assert not [i for i in h.issues if "sources disagree" in i.message]


def test_operating_profit_reported_before_exceptional_items() -> None:
    # Only "operating loss" before exceptional items was extracted, not the line after them.
    figures = [
        fig(Line.GROSS_PROFIT, 700),
        fig(Line.ADMINISTRATIVE_EXPENSES, -500),
        fig(Line.OPERATING_PROFIT, 200),
        fig(Line.EXCEPTIONAL_ITEMS, -50),
        fig(Line.FINANCE_COSTS, -20),
        fig(Line.TAX, -30),
        fig(Line.NET_INCOME, 100),
    ]
    h = build_historicals(figures, [FY26])
    year = h.years[0]
    assert year.get(Line.OPERATING_PROFIT) == Decimal(150)
    assert year.lines[Line.OPERATING_PROFIT].origin is Origin.COMPUTED
    assert Line.OTHER_OPERATING_ITEMS not in year.lines  # no plug cancelling the exceptional
    assert year.get(Line.PROFIT_BEFORE_TAX) == Decimal(130)
    assert h.passed
    assert any(
        i.severity is Severity.INFO and "before exceptional_items" in i.message for i in h.issues
    )


def test_year_without_any_statement_is_a_missing_input_warning() -> None:
    h = build_historicals([*pnl(FY26), *balance_sheet(FY26), *cash_flow(FY26)], [FY25, FY26])
    fy25 = [i for i in h.issues if i.period == "FY2025"]
    assert [i.severity for i in fy25] == [Severity.WARNING]
    assert "No statements for FY2025" in fy25[0].message


def test_tax_sign_is_reversed_when_that_makes_net_income_tie() -> None:
    figures = [
        fig(Line.PROFIT_BEFORE_TAX, 180),
        fig(Line.TAX, 30),  # a charge printed without brackets
        fig(Line.NET_INCOME, 150),
    ]
    h = build_historicals(figures, [FY26])
    tax = h.years[0].lines[Line.TAX]
    assert tax.amount == Decimal(-30)
    assert "sign reversed" in tax.note
    assert h.passed


def test_aggregate_lines_add_differently_labelled_figures() -> None:
    figures = [
        fig(Line.OTHER_PAYABLES, -200, label="Creditors due within one year"),
        fig(Line.OTHER_PAYABLES, -100, label="Creditors due after one year"),
        fig(Line.OTHER_PAYABLES, -200, label="Creditors due within one year"),  # repeated
    ]
    year = build_historicals(figures, [FY26]).years[0]
    assert year.get(Line.OTHER_PAYABLES) == Decimal(300)


def test_best_ranked_source_wins_and_conflicts_are_reported() -> None:
    figures = [fig(Line.REVENUE, 1000, rank=0), fig(Line.REVENUE, 990, rank=1)]
    h = build_historicals(figures, [FY26])
    assert h.years[0].get(Line.REVENUE) == Decimal(1000)
    assert any("990" in i.message for i in h.issues)


def test_opening_cash_fills_the_prior_year_and_is_checked() -> None:
    figures = [*cash_flow(FY26, opening=250), *balance_sheet(FY26)]
    h = build_historicals(figures, year_ends_back(FY26, 2))
    prior = h.years[0]
    assert prior.lines[Line.CASH].amount == Decimal(250)
    assert prior.lines[Line.CASH].origin is Origin.DERIVED
    assert Line.TOTAL_ASSETS not in prior.lines  # no subtotal from carried-over figures only
    assert not prior.complete
    # Only a carried-over cash figure: the year counts as not covered by the documents.
    assert any(
        i.period == "FY2025" and i.message.startswith("No statements for FY2025") for i in h.issues
    )


def test_opening_cash_mismatch_with_prior_year_fails() -> None:
    figures = [
        *balance_sheet(FY25, cash=250),
        *cash_flow(FY26, opening=260, closing=400),
        *balance_sheet(FY26),
    ]
    h = build_historicals(figures, [FY25, FY26])
    failed = [c for c in h.checks if not c.passed]
    assert [c.name for c in failed] == ["opening_cash_matches_prior_year"]


def test_override_replaces_the_reported_value_and_rechecks() -> None:
    figures = [fig(Line.REVENUE, 1000), fig(Line.COST_OF_SALES, -300), fig(Line.GROSS_PROFIT, 700)]
    overrides = {(Line.REVENUE, FY26): Override(Decimal(1100), "restated in FY27", "cfo")}
    h = build_historicals(figures, [FY26], overrides=overrides)
    revenue = h.years[0].lines[Line.REVENUE]
    assert revenue.origin is Origin.OVERRIDE
    assert revenue.note == "restated in FY27"
    assert not h.passed  # gross profit no longer ties: the person sees it


def test_tolerance_absorbs_rounding_in_thousands() -> None:
    figures = [fig(Line.REVENUE, 1000), fig(Line.COST_OF_SALES, -301), fig(Line.GROSS_PROFIT, 700)]
    assert build_historicals(figures, [FY26], tolerance=Decimal(1)).passed


def test_year_ends_back_handles_leap_days() -> None:
    assert year_ends_back(date(2024, 2, 29), 2) == [date(2023, 2, 28), date(2024, 2, 29)]
