"""Integrity checks run after every stage that produces numbers.

Each check returns a ``CheckResult`` instead of raising, so the orchestrator can store it,
show it in the UI and decide whether the stage may advance.
"""

from dataclasses import dataclass
from decimal import Decimal

from fin_engine.money import TOLERANCE
from fin_engine.statements import BalanceSheet, CashFlowStatement


@dataclass(frozen=True, slots=True)
class CheckResult:
    name: str
    passed: bool
    difference: Decimal
    detail: str


def balance_sheet_balances(bs: BalanceSheet, tolerance: Decimal = TOLERANCE) -> CheckResult:
    """Assets must equal liabilities plus equity."""
    diff = bs.total_assets - (bs.total_liabilities + bs.total_equity)
    return CheckResult(
        name="balance_sheet_balances",
        passed=abs(diff) <= tolerance,
        difference=diff,
        detail=f"{bs.period.label}: assets - (liabilities + equity) = {diff}",
    )


def cash_reconciles(
    opening: BalanceSheet,
    closing: BalanceSheet,
    cash_flow: CashFlowStatement,
    tolerance: Decimal = TOLERANCE,
) -> CheckResult:
    """Opening cash plus net cash flow must equal closing cash."""
    diff = opening.cash + cash_flow.net_change_in_cash - closing.cash
    return CheckResult(
        name="cash_reconciles",
        passed=abs(diff) <= tolerance,
        difference=diff,
        detail=f"{cash_flow.period.label}: opening + net flow - closing = {diff}",
    )
