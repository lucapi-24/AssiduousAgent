"""Core statement types for a 3-way integrated model (P&L, balance sheet, cash flow)."""

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

ZERO = Decimal(0)


@dataclass(frozen=True, slots=True)
class Period:
    """A reporting period, e.g. a fiscal year or a month of the budget."""

    start: date
    end: date
    label: str

    def __post_init__(self) -> None:
        if self.end < self.start:
            msg = f"Period {self.label!r} ends before it starts"
            raise ValueError(msg)


@dataclass(frozen=True, slots=True)
class IncomeStatement:
    period: Period
    revenue: Decimal
    cost_of_sales: Decimal = ZERO
    operating_expenses: Decimal = ZERO
    depreciation_amortisation: Decimal = ZERO
    net_interest: Decimal = ZERO
    tax: Decimal = ZERO

    @property
    def gross_profit(self) -> Decimal:
        return self.revenue - self.cost_of_sales

    @property
    def ebitda(self) -> Decimal:
        return self.gross_profit - self.operating_expenses

    @property
    def ebit(self) -> Decimal:
        return self.ebitda - self.depreciation_amortisation

    @property
    def net_income(self) -> Decimal:
        return self.ebit - self.net_interest - self.tax


@dataclass(frozen=True, slots=True)
class BalanceSheet:
    period: Period
    cash: Decimal
    other_assets: dict[str, Decimal] = field(default_factory=dict)
    liabilities: dict[str, Decimal] = field(default_factory=dict)
    equity: dict[str, Decimal] = field(default_factory=dict)

    @property
    def total_assets(self) -> Decimal:
        return self.cash + sum(self.other_assets.values(), ZERO)

    @property
    def total_liabilities(self) -> Decimal:
        return sum(self.liabilities.values(), ZERO)

    @property
    def total_equity(self) -> Decimal:
        return sum(self.equity.values(), ZERO)


@dataclass(frozen=True, slots=True)
class CashFlowStatement:
    period: Period
    operating: Decimal
    investing: Decimal
    financing: Decimal

    @property
    def net_change_in_cash(self) -> Decimal:
        return self.operating + self.investing + self.financing
