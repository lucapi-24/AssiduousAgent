"""A small, balanced company for tests of the forecast and scenarios (not used in production)."""

from datetime import date
from decimal import Decimal

from fin_engine.drivers import DriverKey
from fin_engine.historicals import Figure, FiscalYear, Line, build_historicals

FY26 = date(2026, 6, 30)
D = Decimal


def small_company_year(cash: int = 500, receivables: int = 250, payables: int = 100) -> FiscalYear:
    """A small company: revenue 1,000, gross margin 80%, cash opex 700, D&A 50."""

    def f(line: Line, amount: int) -> Figure:
        return Figure(line, FY26, D(amount), f"{line}")

    figures = [
        f(Line.REVENUE, 1000),
        f(Line.COST_OF_SALES, -200),
        f(Line.ADMINISTRATIVE_EXPENSES, -750),  # includes D&A of 50
        f(Line.DEPRECIATION_AMORTISATION, 50),
        f(Line.OPERATING_PROFIT, 50),
        f(Line.FINANCE_COSTS, -10),
        f(Line.PROFIT_BEFORE_TAX, 40),
        f(Line.TAX, -10),
        f(Line.NET_INCOME, 30),
        f(Line.INTANGIBLE_ASSETS, 300),
        f(Line.PROPERTY_PLANT_EQUIPMENT, 200),
        f(Line.TRADE_RECEIVABLES, receivables),
        f(Line.CASH, cash),
        f(Line.TOTAL_ASSETS, 500 + receivables + cash),
        f(Line.TRADE_PAYABLES, payables),
        f(Line.BORROWINGS_NON_CURRENT, 100),
        f(Line.SHARE_CAPITAL, 10),
        f(Line.RETAINED_EARNINGS, 390 + receivables + cash - payables),
        f(Line.CAPEX, -40),
        f(Line.CAPITALISED_DEVELOPMENT, -60),
    ]
    return build_historicals(figures, [FY26]).years[0]


SMALL_COMPANY_DRIVERS: dict[DriverKey, Decimal] = {
    DriverKey.REVENUE_GROWTH: D("0.2"),
    DriverKey.GROSS_MARGIN: D("0.8"),
    DriverKey.OPEX_GROWTH: D("0.1"),
    DriverKey.INVESTMENT_TO_REVENUE: D("0.1"),
    DriverKey.DA_TO_FIXED_ASSETS: D("0.1"),
    DriverKey.DEBTOR_DAYS: D(73),
    DriverKey.CREDITOR_DAYS: D(30),
    DriverKey.TAX_RATE: D("0.25"),
    DriverKey.FINANCE_COSTS: D(10),
}
