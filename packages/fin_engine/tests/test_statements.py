from datetime import date
from decimal import Decimal

import pytest

from fin_engine import IncomeStatement, Period

FY25 = Period(date(2024, 7, 1), date(2025, 6, 30), "FY25")


def test_income_statement_subtotals() -> None:
    pnl = IncomeStatement(
        period=FY25,
        revenue=Decimal(1000),
        cost_of_sales=Decimal(300),
        operating_expenses=Decimal(400),
        depreciation_amortisation=Decimal(50),
        net_interest=Decimal(10),
        tax=Decimal(40),
    )
    assert pnl.gross_profit == Decimal(700)
    assert pnl.ebitda == Decimal(300)
    assert pnl.ebit == Decimal(250)
    assert pnl.net_income == Decimal(200)


def test_period_rejects_inverted_dates() -> None:
    with pytest.raises(ValueError, match="ends before it starts"):
        Period(date(2025, 6, 30), date(2024, 7, 1), "bad")
