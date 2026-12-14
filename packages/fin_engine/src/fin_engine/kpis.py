"""Corporate finance metrics computed from the historical statements.

Ratios are fractions (``0.25`` is 25 %). A metric is left out when an input it needs is
missing or a denominator is zero, rather than shown as zero.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum

from fin_engine.historicals import FiscalYear, Historicals, Line

DAYS_IN_YEAR = Decimal(365)
MONTHS_IN_YEAR = Decimal(12)


class Kpi(StrEnum):
    REVENUE_GROWTH = "revenue_growth"
    GROSS_MARGIN = "gross_margin"
    OPEX = "opex"  # distribution + administrative expenses (positive)
    OPEX_GROWTH = "opex_growth"
    OPEX_TO_REVENUE = "opex_to_revenue"
    EBITDA = "ebitda"  # operating profit before exceptional items and D&A
    EBITDA_MARGIN = "ebitda_margin"
    OPERATING_MARGIN = "operating_margin"
    NET_MARGIN = "net_margin"
    EFFECTIVE_TAX_RATE = "effective_tax_rate"
    INVESTMENT = "investment"  # capex + capitalised development (positive)
    INVESTMENT_TO_REVENUE = "investment_to_revenue"
    DA_TO_FIXED_ASSETS = "da_to_fixed_assets"
    FREE_CASH_FLOW = "free_cash_flow"  # operating cash flow less investment
    MONTHLY_BURN = "monthly_burn"  # only when free cash flow is negative
    RUNWAY_MONTHS = "runway_months"
    NET_CASH = "net_cash"  # cash less borrowings and leases
    DEBTOR_DAYS = "debtor_days"
    CREDITOR_DAYS = "creditor_days"
    REVENUE_PER_CUSTOMER = "revenue_per_customer"
    COST_PER_HEAD = "cost_per_head"


# Statement lines each KPI reads, so that a KPI can cite the documents behind those lines.
KPI_INPUTS: dict[Kpi, tuple[Line, ...]] = {
    Kpi.REVENUE_GROWTH: (Line.REVENUE,),
    Kpi.GROSS_MARGIN: (Line.REVENUE, Line.GROSS_PROFIT),
    Kpi.OPEX: (Line.DISTRIBUTION_COSTS, Line.ADMINISTRATIVE_EXPENSES),
    Kpi.OPEX_GROWTH: (Line.DISTRIBUTION_COSTS, Line.ADMINISTRATIVE_EXPENSES),
    Kpi.OPEX_TO_REVENUE: (Line.REVENUE, Line.DISTRIBUTION_COSTS, Line.ADMINISTRATIVE_EXPENSES),
    Kpi.EBITDA: (Line.OPERATING_PROFIT, Line.EXCEPTIONAL_ITEMS, Line.DEPRECIATION_AMORTISATION),
    Kpi.EBITDA_MARGIN: (
        Line.REVENUE,
        Line.OPERATING_PROFIT,
        Line.EXCEPTIONAL_ITEMS,
        Line.DEPRECIATION_AMORTISATION,
    ),
    Kpi.OPERATING_MARGIN: (Line.REVENUE, Line.OPERATING_PROFIT),
    Kpi.NET_MARGIN: (Line.REVENUE, Line.NET_INCOME),
    Kpi.EFFECTIVE_TAX_RATE: (Line.PROFIT_BEFORE_TAX, Line.TAX),
    Kpi.INVESTMENT: (Line.CAPEX, Line.CAPITALISED_DEVELOPMENT),
    Kpi.INVESTMENT_TO_REVENUE: (Line.REVENUE, Line.CAPEX, Line.CAPITALISED_DEVELOPMENT),
    Kpi.DA_TO_FIXED_ASSETS: (
        Line.DEPRECIATION_AMORTISATION,
        Line.INTANGIBLE_ASSETS,
        Line.PROPERTY_PLANT_EQUIPMENT,
    ),
    Kpi.FREE_CASH_FLOW: (Line.CASH_FROM_OPERATIONS, Line.CAPEX, Line.CAPITALISED_DEVELOPMENT),
    Kpi.MONTHLY_BURN: (Line.CASH_FROM_OPERATIONS, Line.CAPEX, Line.CAPITALISED_DEVELOPMENT),
    Kpi.RUNWAY_MONTHS: (
        Line.CASH,
        Line.CASH_FROM_OPERATIONS,
        Line.CAPEX,
        Line.CAPITALISED_DEVELOPMENT,
    ),
    Kpi.NET_CASH: (
        Line.CASH,
        Line.BORROWINGS_CURRENT,
        Line.BORROWINGS_NON_CURRENT,
        Line.LEASE_LIABILITIES,
    ),
    Kpi.DEBTOR_DAYS: (Line.REVENUE, Line.TRADE_RECEIVABLES),
    Kpi.CREDITOR_DAYS: (
        Line.TRADE_PAYABLES,
        Line.COST_OF_SALES,
        Line.DISTRIBUTION_COSTS,
        Line.ADMINISTRATIVE_EXPENSES,
    ),
    Kpi.REVENUE_PER_CUSTOMER: (Line.REVENUE, Line.CUSTOMER_COUNT),
    Kpi.COST_PER_HEAD: (Line.DISTRIBUTION_COSTS, Line.ADMINISTRATIVE_EXPENSES, Line.HEADCOUNT),
}


@dataclass(frozen=True, slots=True)
class YearKpis:
    label: str
    values: Mapping[Kpi, Decimal]


def _ratio(num: Decimal | None, den: Decimal | None) -> Decimal | None:
    if num is None or den is None or den == 0:
        return None
    return num / den


def _growth(now: Decimal | None, before: Decimal | None) -> Decimal | None:
    ratio = _ratio(now, before)
    return None if ratio is None or before is None or before < 0 else ratio - 1


def _opex(year: FiscalYear) -> Decimal | None:
    if year.get(Line.ADMINISTRATIVE_EXPENSES) is None:
        return None
    return -(year.value(Line.DISTRIBUTION_COSTS) + year.value(Line.ADMINISTRATIVE_EXPENSES))


def _investment(year: FiscalYear) -> Decimal | None:
    lines = (Line.CAPEX, Line.CAPITALISED_DEVELOPMENT)
    if all(year.get(line) is None for line in lines):
        return None
    return -sum((year.value(line) for line in lines), Decimal(0))


def year_kpis(year: FiscalYear, prior: FiscalYear | None) -> YearKpis:
    revenue = year.get(Line.REVENUE)
    opex = _opex(year)
    operating = year.get(Line.OPERATING_PROFIT)
    ebitda = (
        None
        if operating is None
        else operating
        - year.value(Line.EXCEPTIONAL_ITEMS)
        + year.value(Line.DEPRECIATION_AMORTISATION)
    )
    investment = _investment(year)
    cfo = year.get(Line.CASH_FROM_OPERATIONS)
    fcf = None if cfo is None else cfo - (investment or Decimal(0))
    burn = -fcf / MONTHS_IN_YEAR if fcf is not None and fcf < 0 else None
    cash = year.get(Line.CASH)
    fixed_assets = year.value(Line.INTANGIBLE_ASSETS) + year.value(Line.PROPERTY_PLANT_EQUIPMENT)
    debt = sum(
        (
            year.value(line)
            for line in (
                Line.BORROWINGS_CURRENT,
                Line.BORROWINGS_NON_CURRENT,
                Line.LEASE_LIABILITIES,
            )
        ),
        Decimal(0),
    )
    costs = -(
        year.value(Line.COST_OF_SALES)
        + year.value(Line.DISTRIBUTION_COSTS)
        + year.value(Line.ADMINISTRATIVE_EXPENSES)
    )
    pbt, tax = year.get(Line.PROFIT_BEFORE_TAX), year.get(Line.TAX)

    values: dict[Kpi, Decimal | None] = {
        Kpi.REVENUE_GROWTH: _growth(revenue, prior.get(Line.REVENUE) if prior else None),
        Kpi.GROSS_MARGIN: _ratio(year.get(Line.GROSS_PROFIT), revenue),
        Kpi.OPEX: opex,
        Kpi.OPEX_GROWTH: _growth(opex, _opex(prior) if prior else None),
        Kpi.OPEX_TO_REVENUE: _ratio(opex, revenue),
        Kpi.EBITDA: ebitda,
        Kpi.EBITDA_MARGIN: _ratio(ebitda, revenue),
        Kpi.OPERATING_MARGIN: _ratio(operating, revenue),
        Kpi.NET_MARGIN: _ratio(year.get(Line.NET_INCOME), revenue),
        Kpi.EFFECTIVE_TAX_RATE: None if tax is None else _ratio(-tax, pbt),
        Kpi.INVESTMENT: investment,
        Kpi.INVESTMENT_TO_REVENUE: _ratio(investment, revenue),
        Kpi.DA_TO_FIXED_ASSETS: _ratio(year.get(Line.DEPRECIATION_AMORTISATION), fixed_assets),
        Kpi.FREE_CASH_FLOW: fcf,
        Kpi.MONTHLY_BURN: burn,
        Kpi.RUNWAY_MONTHS: _ratio(cash, burn),
        Kpi.NET_CASH: None if cash is None else cash - debt,
        Kpi.DEBTOR_DAYS: _ratio(year.get(Line.TRADE_RECEIVABLES), revenue),
        Kpi.CREDITOR_DAYS: _ratio(year.get(Line.TRADE_PAYABLES), costs),
        Kpi.REVENUE_PER_CUSTOMER: _ratio(revenue, year.get(Line.CUSTOMER_COUNT)),
        Kpi.COST_PER_HEAD: _ratio(opex, year.get(Line.HEADCOUNT)),
    }
    for days in (Kpi.DEBTOR_DAYS, Kpi.CREDITOR_DAYS):
        ratio = values[days]
        values[days] = None if ratio is None else ratio * DAYS_IN_YEAR
    return YearKpis(year.label, {k: v for k, v in values.items() if v is not None})


def compute_kpis(historicals: Historicals) -> list[YearKpis]:
    years = historicals.years
    return [year_kpis(year, years[i - 1] if i else None) for i, year in enumerate(years)]
