from datetime import date
from decimal import Decimal

from hypothesis import given
from hypothesis import strategies as st

from fin_engine import (
    BalanceSheet,
    CashFlowStatement,
    Period,
    balance_sheet_balances,
    cash_reconciles,
)

FY24 = Period(date(2023, 7, 1), date(2024, 6, 30), "FY24")
FY25 = Period(date(2024, 7, 1), date(2025, 6, 30), "FY25")

amounts = st.decimals(min_value=-(10**9), max_value=10**9, places=2, allow_nan=False)


@given(cash=amounts, receivables=amounts, debt=amounts)
def test_balance_sheet_with_plug_equity_always_balances(
    cash: Decimal, receivables: Decimal, debt: Decimal
) -> None:
    equity = cash + receivables - debt
    bs = BalanceSheet(
        period=FY25,
        cash=cash,
        other_assets={"receivables": receivables},
        liabilities={"debt": debt},
        equity={"retained_earnings": equity},
    )
    assert balance_sheet_balances(bs).passed


def test_unbalanced_balance_sheet_is_reported() -> None:
    bs = BalanceSheet(period=FY25, cash=Decimal(100), equity={"share_capital": Decimal(90)})
    result = balance_sheet_balances(bs)
    assert not result.passed
    assert result.difference == Decimal(10)


def test_cash_reconciles() -> None:
    opening = BalanceSheet(period=FY24, cash=Decimal(500))
    closing = BalanceSheet(period=FY25, cash=Decimal(650))
    cf = CashFlowStatement(
        period=FY25, operating=Decimal(300), investing=Decimal(-100), financing=Decimal(-50)
    )
    assert cash_reconciles(opening, closing, cf).passed


def test_cash_mismatch_is_reported() -> None:
    opening = BalanceSheet(period=FY24, cash=Decimal(500))
    closing = BalanceSheet(period=FY25, cash=Decimal(700))
    cf = CashFlowStatement(
        period=FY25, operating=Decimal(100), investing=Decimal(0), financing=Decimal(0)
    )
    result = cash_reconciles(opening, closing, cf)
    assert not result.passed
    assert result.difference == Decimal(-100)
