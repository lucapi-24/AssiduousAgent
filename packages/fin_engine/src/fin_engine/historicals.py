"""Historical P&L, balance sheet and cash flow built from reported figures.

The engine never invents a number. Every line of a year is one of:

- ``reported``: taken from a document (the caller keeps the citation behind each source id);
- ``derived``: the one missing part of an accounting identity (cost of sales = gross profit -
  revenue; liabilities = assets - equity; cash from operations = net change - investing -
  financing);
- ``computed``: a subtotal that was not reported, the sum of its parts;
- ``plug``: a visible "other" line that closes the gap between a reported total and the parts
  that were extracted (e.g. provisions that were not mapped to a known line). It is always
  reported as a warning so a person can review it;
- ``override``: a value a person typed, with their reason.

Identities that must hold without a plug (gross profit, net income, the balance sheet, net
change in cash, cash reconciliation, cash on the balance sheet) become checks.

Sign convention: P&L lines are signed contributions to profit (income positive, costs
negative); assets, liabilities and the D&A memo line are positive; equity and cash flows keep
their sign.
"""

from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from enum import StrEnum
from itertools import islice, pairwise, product

from fin_engine.checks import CheckResult
from fin_engine.money import TOLERANCE

ZERO = Decimal(0)
MAX_COMBINATIONS = 512  # candidate combinations tried per identity
# Rank of figures carried over from an adjacent year (opening cash ↔ prior closing cash): they
# only fill gaps, and the lines they fill count as derived, not reported.
CARRIED_RANK: tuple[int, ...] = (10**6,)


class StatementKind(StrEnum):
    INCOME_STATEMENT = "income_statement"
    BALANCE_SHEET = "balance_sheet"
    CASH_FLOW = "cash_flow"
    OPERATING = "operating"  # non-financial KPIs used as drivers


class Line(StrEnum):
    # Income statement
    REVENUE = "revenue"
    COST_OF_SALES = "cost_of_sales"
    GROSS_PROFIT = "gross_profit"
    OTHER_OPERATING_INCOME = "other_operating_income"
    DISTRIBUTION_COSTS = "distribution_costs"
    ADMINISTRATIVE_EXPENSES = "administrative_expenses"
    EXCEPTIONAL_ITEMS = "exceptional_items"
    OTHER_OPERATING_ITEMS = "other_operating_items"  # plug
    OPERATING_PROFIT = "operating_profit"
    FINANCE_INCOME = "finance_income"
    FINANCE_COSTS = "finance_costs"
    OTHER_FINANCE_ITEMS = "other_finance_items"  # plug
    PROFIT_BEFORE_TAX = "profit_before_tax"
    TAX = "tax"
    NET_INCOME = "net_income"
    DEPRECIATION_AMORTISATION = "depreciation_amortisation"  # memo, included in costs above
    # Balance sheet
    INTANGIBLE_ASSETS = "intangible_assets"
    PROPERTY_PLANT_EQUIPMENT = "property_plant_equipment"
    INVESTMENTS = "investments"
    INVENTORIES = "inventories"
    TRADE_RECEIVABLES = "trade_receivables"
    OTHER_RECEIVABLES = "other_receivables"
    CASH = "cash"
    OTHER_ASSETS = "other_assets"  # plug
    TOTAL_ASSETS = "total_assets"
    TRADE_PAYABLES = "trade_payables"
    OTHER_PAYABLES = "other_payables"
    BORROWINGS_CURRENT = "borrowings_current"
    BORROWINGS_NON_CURRENT = "borrowings_non_current"
    LEASE_LIABILITIES = "lease_liabilities"
    DEFERRED_INCOME = "deferred_income"
    DEFERRED_CONSIDERATION = "deferred_consideration"  # owed for an acquisition
    OTHER_LIABILITIES = "other_liabilities"  # plug
    # As printed when the balance sheet shows only "creditors due within / after one year":
    # reported for reference, never added to the breakdown above (the notes give that).
    CURRENT_LIABILITIES = "current_liabilities"
    NON_CURRENT_LIABILITIES = "non_current_liabilities"
    TOTAL_LIABILITIES = "total_liabilities"
    SHARE_CAPITAL = "share_capital"
    SHARE_PREMIUM = "share_premium"
    RETAINED_EARNINGS = "retained_earnings"
    OTHER_RESERVES = "other_reserves"
    OTHER_EQUITY = "other_equity"  # plug
    TOTAL_EQUITY = "total_equity"
    # Cash flow
    CASH_FROM_OPERATIONS = "cash_from_operations"
    CAPEX = "capex"
    CAPITALISED_DEVELOPMENT = "capitalised_development"
    OTHER_INVESTING = "other_investing"  # plug
    CASH_FROM_INVESTING = "cash_from_investing"
    PROCEEDS_SHARE_ISSUE = "proceeds_share_issue"
    PROCEEDS_BORROWINGS = "proceeds_borrowings"
    REPAYMENT_BORROWINGS = "repayment_borrowings"
    OTHER_FINANCING = "other_financing"  # plug
    CASH_FROM_FINANCING = "cash_from_financing"
    NET_CHANGE_IN_CASH = "net_change_in_cash"
    OPENING_CASH = "opening_cash"
    CLOSING_CASH = "closing_cash"
    # Operating KPIs
    CUSTOMER_COUNT = "customer_count"
    HEADCOUNT = "headcount"


class Sign(StrEnum):
    POSITIVE = "positive"  # stored as the absolute value
    NEGATIVE = "negative"  # stored as minus the absolute value
    AS_REPORTED = "as_reported"
    EITHER = "either"  # as reported, but an identity may flip it (tax credit vs charge)


@dataclass(frozen=True, slots=True)
class LineSpec:
    statement: StatementKind
    sign: Sign
    # Several differently-labelled figures from one source add up (e.g. depreciation and
    # amortisation, or creditors due within and after one year).
    aggregate: bool = False


_P, _B, _C, _O = (
    StatementKind.INCOME_STATEMENT,
    StatementKind.BALANCE_SHEET,
    StatementKind.CASH_FLOW,
    StatementKind.OPERATING,
)
L = Line
LINE_SPECS: dict[Line, LineSpec] = {
    L.REVENUE: LineSpec(_P, Sign.POSITIVE),
    L.COST_OF_SALES: LineSpec(_P, Sign.NEGATIVE),
    L.GROSS_PROFIT: LineSpec(_P, Sign.AS_REPORTED),
    L.OTHER_OPERATING_INCOME: LineSpec(_P, Sign.EITHER),
    L.DISTRIBUTION_COSTS: LineSpec(_P, Sign.NEGATIVE),
    L.ADMINISTRATIVE_EXPENSES: LineSpec(_P, Sign.NEGATIVE),
    L.EXCEPTIONAL_ITEMS: LineSpec(_P, Sign.EITHER, aggregate=True),
    L.OTHER_OPERATING_ITEMS: LineSpec(_P, Sign.AS_REPORTED),
    L.OPERATING_PROFIT: LineSpec(_P, Sign.AS_REPORTED),
    L.FINANCE_INCOME: LineSpec(_P, Sign.POSITIVE),
    L.FINANCE_COSTS: LineSpec(_P, Sign.NEGATIVE),
    L.OTHER_FINANCE_ITEMS: LineSpec(_P, Sign.AS_REPORTED),
    L.PROFIT_BEFORE_TAX: LineSpec(_P, Sign.AS_REPORTED),
    L.TAX: LineSpec(_P, Sign.EITHER),
    L.NET_INCOME: LineSpec(_P, Sign.AS_REPORTED),
    L.DEPRECIATION_AMORTISATION: LineSpec(_P, Sign.POSITIVE, aggregate=True),
    L.INTANGIBLE_ASSETS: LineSpec(_B, Sign.POSITIVE, aggregate=True),
    L.PROPERTY_PLANT_EQUIPMENT: LineSpec(_B, Sign.POSITIVE, aggregate=True),
    L.INVESTMENTS: LineSpec(_B, Sign.POSITIVE, aggregate=True),
    L.INVENTORIES: LineSpec(_B, Sign.POSITIVE),
    L.TRADE_RECEIVABLES: LineSpec(_B, Sign.POSITIVE),
    L.OTHER_RECEIVABLES: LineSpec(_B, Sign.POSITIVE, aggregate=True),
    L.CASH: LineSpec(_B, Sign.AS_REPORTED),
    L.OTHER_ASSETS: LineSpec(_B, Sign.AS_REPORTED),
    L.TOTAL_ASSETS: LineSpec(_B, Sign.POSITIVE),
    L.TRADE_PAYABLES: LineSpec(_B, Sign.POSITIVE),
    L.OTHER_PAYABLES: LineSpec(_B, Sign.POSITIVE, aggregate=True),
    L.BORROWINGS_CURRENT: LineSpec(_B, Sign.POSITIVE, aggregate=True),
    L.BORROWINGS_NON_CURRENT: LineSpec(_B, Sign.POSITIVE, aggregate=True),
    L.LEASE_LIABILITIES: LineSpec(_B, Sign.POSITIVE, aggregate=True),
    L.DEFERRED_INCOME: LineSpec(_B, Sign.POSITIVE),
    L.DEFERRED_CONSIDERATION: LineSpec(_B, Sign.POSITIVE, aggregate=True),
    L.OTHER_LIABILITIES: LineSpec(_B, Sign.AS_REPORTED),
    L.CURRENT_LIABILITIES: LineSpec(_B, Sign.POSITIVE),
    L.NON_CURRENT_LIABILITIES: LineSpec(_B, Sign.POSITIVE),
    L.TOTAL_LIABILITIES: LineSpec(_B, Sign.POSITIVE),
    L.SHARE_CAPITAL: LineSpec(_B, Sign.AS_REPORTED),
    L.SHARE_PREMIUM: LineSpec(_B, Sign.AS_REPORTED),
    L.RETAINED_EARNINGS: LineSpec(_B, Sign.AS_REPORTED),
    L.OTHER_RESERVES: LineSpec(_B, Sign.AS_REPORTED, aggregate=True),
    L.OTHER_EQUITY: LineSpec(_B, Sign.AS_REPORTED),
    L.TOTAL_EQUITY: LineSpec(_B, Sign.AS_REPORTED),
    L.CASH_FROM_OPERATIONS: LineSpec(_C, Sign.AS_REPORTED),
    L.CAPEX: LineSpec(_C, Sign.NEGATIVE, aggregate=True),
    L.CAPITALISED_DEVELOPMENT: LineSpec(_C, Sign.NEGATIVE, aggregate=True),
    L.OTHER_INVESTING: LineSpec(_C, Sign.AS_REPORTED),
    L.CASH_FROM_INVESTING: LineSpec(_C, Sign.AS_REPORTED),
    L.PROCEEDS_SHARE_ISSUE: LineSpec(_C, Sign.POSITIVE, aggregate=True),
    L.PROCEEDS_BORROWINGS: LineSpec(_C, Sign.POSITIVE, aggregate=True),
    L.REPAYMENT_BORROWINGS: LineSpec(_C, Sign.NEGATIVE, aggregate=True),
    L.OTHER_FINANCING: LineSpec(_C, Sign.AS_REPORTED),
    L.CASH_FROM_FINANCING: LineSpec(_C, Sign.AS_REPORTED),
    L.NET_CHANGE_IN_CASH: LineSpec(_C, Sign.AS_REPORTED),
    L.OPENING_CASH: LineSpec(_C, Sign.AS_REPORTED),
    L.CLOSING_CASH: LineSpec(_C, Sign.AS_REPORTED),
    L.CUSTOMER_COUNT: LineSpec(_O, Sign.POSITIVE),
    L.HEADCOUNT: LineSpec(_O, Sign.POSITIVE),
}
PLUG_LINES = frozenset(
    {
        L.OTHER_OPERATING_ITEMS,
        L.OTHER_FINANCE_ITEMS,
        L.OTHER_ASSETS,
        L.OTHER_LIABILITIES,
        L.OTHER_EQUITY,
        L.OTHER_INVESTING,
        L.OTHER_FINANCING,
    }
)


@dataclass(frozen=True, slots=True)
class Identity:
    """``total = sum(coefficient * part)``, solved in the order of ``IDENTITIES``."""

    name: str
    total: Line
    parts: tuple[tuple[Line, int], ...]
    derive: Line | None = None  # the part that may be derived when it is missing
    plug: Line | None = None  # closes a gap with a visible "other" line; None makes it a check
    # A part some companies report the total before (e.g. "operating loss" before exceptional
    # items, which come next as a separate line). If the gap is exactly that part, it is added.
    reported_before: Line | None = None


def _sum_of(*lines: Line) -> tuple[tuple[Line, int], ...]:
    return tuple((line, 1) for line in lines)


IDENTITIES: tuple[Identity, ...] = (
    # Income statement
    Identity(
        "gross_profit_ties",
        L.GROSS_PROFIT,
        _sum_of(L.REVENUE, L.COST_OF_SALES),
        derive=L.COST_OF_SALES,
    ),
    Identity(
        "operating_profit_ties",
        L.OPERATING_PROFIT,
        _sum_of(
            L.GROSS_PROFIT,
            L.OTHER_OPERATING_INCOME,
            L.DISTRIBUTION_COSTS,
            L.ADMINISTRATIVE_EXPENSES,
            L.EXCEPTIONAL_ITEMS,
        ),
        plug=L.OTHER_OPERATING_ITEMS,
        reported_before=L.EXCEPTIONAL_ITEMS,
    ),
    Identity(
        "profit_before_tax_ties",
        L.PROFIT_BEFORE_TAX,
        _sum_of(L.OPERATING_PROFIT, L.FINANCE_INCOME, L.FINANCE_COSTS),
        plug=L.OTHER_FINANCE_ITEMS,
    ),
    Identity("net_income_ties", L.NET_INCOME, _sum_of(L.PROFIT_BEFORE_TAX, L.TAX), derive=L.TAX),
    # Cash flow (before the balance sheet, which takes its cash from the closing cash)
    Identity(
        "cash_from_investing_ties",
        L.CASH_FROM_INVESTING,
        _sum_of(L.CAPEX, L.CAPITALISED_DEVELOPMENT),
        plug=L.OTHER_INVESTING,
    ),
    Identity(
        "cash_from_financing_ties",
        L.CASH_FROM_FINANCING,
        _sum_of(L.PROCEEDS_SHARE_ISSUE, L.PROCEEDS_BORROWINGS, L.REPAYMENT_BORROWINGS),
        plug=L.OTHER_FINANCING,
    ),
    Identity(
        "net_change_in_cash_ties",
        L.NET_CHANGE_IN_CASH,
        _sum_of(L.CASH_FROM_OPERATIONS, L.CASH_FROM_INVESTING, L.CASH_FROM_FINANCING),
        derive=L.CASH_FROM_OPERATIONS,
    ),
    Identity("cash_reconciles", L.CLOSING_CASH, _sum_of(L.OPENING_CASH, L.NET_CHANGE_IN_CASH)),
    Identity("cash_matches_balance_sheet", L.CASH, _sum_of(L.CLOSING_CASH)),
    # Balance sheet
    Identity(
        "total_assets_ties",
        L.TOTAL_ASSETS,
        _sum_of(
            L.INTANGIBLE_ASSETS,
            L.PROPERTY_PLANT_EQUIPMENT,
            L.INVESTMENTS,
            L.INVENTORIES,
            L.TRADE_RECEIVABLES,
            L.OTHER_RECEIVABLES,
            L.CASH,
        ),
        plug=L.OTHER_ASSETS,
    ),
    Identity(
        "total_equity_ties",
        L.TOTAL_EQUITY,
        _sum_of(L.SHARE_CAPITAL, L.SHARE_PREMIUM, L.RETAINED_EARNINGS, L.OTHER_RESERVES),
        plug=L.OTHER_EQUITY,
    ),
    Identity(
        "balance_sheet_balances",
        L.TOTAL_ASSETS,
        _sum_of(L.TOTAL_LIABILITIES, L.TOTAL_EQUITY),
        derive=L.TOTAL_LIABILITIES,
    ),
    Identity(
        "total_liabilities_ties",
        L.TOTAL_LIABILITIES,
        _sum_of(
            L.TRADE_PAYABLES,
            L.OTHER_PAYABLES,
            L.BORROWINGS_CURRENT,
            L.BORROWINGS_NON_CURRENT,
            L.LEASE_LIABILITIES,
            L.DEFERRED_INCOME,
            L.DEFERRED_CONSIDERATION,
        ),
        plug=L.OTHER_LIABILITIES,
    ),
)
# Subtotals: an identity that needs one of these as a part cannot be checked without it.
_SUBTOTALS = frozenset(i.total for i in IDENTITIES)


class Origin(StrEnum):
    REPORTED = "reported"
    DERIVED = "derived"
    COMPUTED = "computed"
    PLUG = "plug"
    OVERRIDE = "override"


class Severity(StrEnum):
    INFO = "info"
    WARNING = "warning"
    ERROR = "error"


@dataclass(frozen=True, slots=True)
class Figure:
    """A reported number. ``source`` is an opaque id the caller resolves to a citation.

    ``rank`` orders sources for the same line and year, lower first (e.g. audited accounts
    before a press release, the line's own statement before a note). Only the best rank is used;
    differing figures from other ranks are reported as conflicts.
    """

    line: Line
    period_end: date
    amount: Decimal
    source: str
    label: str = ""
    rank: tuple[int, ...] = (0,)


@dataclass(frozen=True, slots=True)
class Override:
    amount: Decimal
    reason: str
    author: str


@dataclass(frozen=True, slots=True)
class LineValue:
    amount: Decimal
    origin: Origin
    sources: tuple[str, ...] = ()
    note: str = ""


@dataclass(frozen=True, slots=True)
class Issue:
    severity: Severity
    message: str
    period: str | None = None
    line: Line | None = None


@dataclass(frozen=True, slots=True)
class FiscalYear:
    label: str
    end: date
    lines: Mapping[Line, LineValue]

    def get(self, line: Line) -> Decimal | None:
        value = self.lines.get(line)
        return None if value is None else value.amount

    def value(self, line: Line) -> Decimal:
        """Amount of a line, zero when the company does not report it."""
        return self.lines[line].amount if line in self.lines else ZERO

    def has_statement(self, statement: StatementKind) -> bool:
        return any(
            LINE_SPECS[line].statement is statement
            and value.origin in {Origin.REPORTED, Origin.OVERRIDE}
            for line, value in self.lines.items()
        )

    @property
    def complete(self) -> bool:
        return all(
            self.has_statement(s)
            for s in (
                StatementKind.INCOME_STATEMENT,
                StatementKind.BALANCE_SHEET,
                StatementKind.CASH_FLOW,
            )
        )


@dataclass(frozen=True, slots=True)
class Historicals:
    years: tuple[FiscalYear, ...]  # oldest first
    checks: tuple[CheckResult, ...]
    issues: tuple[Issue, ...]

    @property
    def passed(self) -> bool:
        return all(c.passed for c in self.checks)

    def year(self, label: str) -> FiscalYear:
        return next(y for y in self.years if y.label == label)


def show(amount: Decimal) -> str:
    """An amount for messages: no trailing zeros from database decimals, thousands grouped."""
    return f"{amount.normalize():,f}" if amount != amount.to_integral() else f"{amount:,.0f}"


def fiscal_label(end: date) -> str:
    return f"FY{end.year}"


def previous_year_end(end: date) -> date:
    try:
        return end.replace(year=end.year - 1)
    except ValueError:  # 29 February
        return end.replace(year=end.year - 1, day=28)


def year_ends_back(latest: date, years: int) -> list[date]:
    """``years`` consecutive fiscal year ends ending at ``latest``, oldest first."""
    ends = [latest]
    for _ in range(years - 1):
        ends.append(previous_year_end(ends[-1]))
    return ends[::-1]


# --- Candidates ----------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class _Candidate:
    amount: Decimal
    sources: tuple[str, ...]
    flipped: bool = False
    origin: Origin = Origin.REPORTED


def _normalise(line: Line, amount: Decimal) -> Decimal:
    sign = LINE_SPECS[line].sign
    if sign is Sign.POSITIVE:
        return abs(amount)
    if sign is Sign.NEGATIVE:
        return -abs(amount)
    return amount


def _candidates(
    line: Line, figures: Sequence[Figure], tolerance: Decimal
) -> tuple[list[_Candidate], list[Figure]]:
    """Candidates from the best-ranked figures, and the other-ranked figures that disagree."""
    best = min(f.rank for f in figures)
    kept = [f for f in figures if f.rank == best]
    origin = Origin.DERIVED if best == CARRIED_RANK else Origin.REPORTED
    if LINE_SPECS[line].aggregate:
        distinct: dict[tuple[str, Decimal], list[str]] = {}
        for f in kept:
            distinct.setdefault((f.label.strip().lower(), _normalise(line, f.amount)), []).append(
                f.source
            )
        total = sum((amount for _, amount in distinct), ZERO)
        sources = tuple(s for group in distinct.values() for s in group)
        cands = [_Candidate(total, sources, origin=origin)]
    else:
        by_amount: dict[Decimal, list[str]] = {}
        for f in kept:
            by_amount.setdefault(_normalise(line, f.amount), []).append(f.source)
        # Most-cited first; ties keep document order.
        ordered = sorted(by_amount.items(), key=lambda kv: -len(kv[1]))
        cands = [_Candidate(amount, tuple(srcs), origin=origin) for amount, srcs in ordered]
    if LINE_SPECS[line].sign is Sign.EITHER:
        cands += [
            _Candidate(-c.amount, c.sources, flipped=True, origin=origin) for c in cands if c.amount
        ]
    conflicts = [
        f
        for f in figures
        if f.rank != best
        and all(abs(_normalise(line, f.amount) - c.amount) > tolerance for c in cands)
    ]
    return cands, conflicts


# --- Solving one year -----------------------------------------------------------------------


@dataclass
class _YearSolver:
    label: str
    tolerance: Decimal
    resolved: dict[Line, LineValue] = field(default_factory=dict)
    pending: dict[Line, list[_Candidate]] = field(default_factory=dict)
    checks: list[CheckResult] = field(default_factory=list)
    issues: list[Issue] = field(default_factory=list)

    def add_candidates(self, line: Line, cands: list[_Candidate]) -> None:
        if len(cands) == 1:
            self._resolve(line, cands[0])
        else:
            self.pending[line] = cands

    def _resolve(self, line: Line, cand: _Candidate) -> None:
        note = "sign reversed to make the statement tie" if cand.flipped else ""
        if cand.origin is Origin.DERIVED:
            note = "carried over from the adjacent year"
        self.resolved[line] = LineValue(cand.amount, cand.origin, cand.sources, note)
        self.pending.pop(line, None)
        if cand.flipped:
            self.issues.append(
                Issue(Severity.INFO, f"{line} sign reversed to tie", self.label, line)
            )

    def _resolve_default(self, line: Line) -> None:
        cands = self.pending[line]
        if len({c.amount for c in cands if not c.flipped}) > 1:
            shown = ", ".join(show(c.amount) for c in cands if not c.flipped)
            self.issues.append(
                Issue(
                    Severity.WARNING,
                    f"{line}: sources disagree ({shown}); used the most cited",
                    self.label,
                    line,
                )
            )
        self._resolve(line, cands[0])

    def resolve_remaining(self) -> None:
        for line in list(self.pending):
            self._resolve_default(line)

    def choose_jointly(self) -> None:
        """Settle duplicates by any identity that ties before any falls back to "most cited".

        Identities run in order and resolve leftovers by default, so a cash flow subtotal with
        two candidates (e.g. the "Net cash used in investing activities" row and a component the
        model also tagged as the total) would be fixed by its own identity, which has no breakdown
        to choose with, before ``net_change_in_cash_ties`` could pick the combination that ties.
        """
        while True:
            pending = len(self.pending)
            for identity in IDENTITIES:
                self._choose_candidates(identity)
            if len(self.pending) == pending:
                return

    def _choose_candidates(self, identity: Identity) -> None:
        members = [identity.total, *(line for line, _ in identity.parts)]
        multi = [m for m in members if m in self.pending]
        if not multi:
            return
        known = {line: v.amount for line, v in self.resolved.items()}
        options = product(*(self.pending[m] for m in multi))
        for combo in islice(options, MAX_COMBINATIONS):
            trial = {**known, **{m: c.amount for m, c in zip(multi, combo, strict=True)}}
            if identity.total not in trial:
                return  # no total to choose against
            parts = sum((coef * trial.get(line, ZERO) for line, coef in identity.parts), ZERO)
            if abs(trial[identity.total] - parts) <= self.tolerance:
                for m, c in zip(multi, combo, strict=True):
                    self._resolve(m, c)
                return

    def apply(self, identity: Identity) -> None:
        self._choose_candidates(identity)
        for line in [identity.total, *(line for line, _ in identity.parts)]:
            if line in self.pending:
                self._resolve_default(line)

        total = self.resolved.get(identity.total)
        known = [(line, coef) for line, coef in identity.parts if line in self.resolved]
        missing_subtotals = [
            line
            for line, _ in identity.parts
            if line not in self.resolved and line in _SUBTOTALS and line != identity.derive
        ]
        parts_sum = sum((coef * self.resolved[line].amount for line, coef in known), ZERO)
        sources = tuple(s for line, _ in known for s in self.resolved[line].sources)

        if total is None:
            # A subtotal needs at least one part read from this year's statements.
            first_hand = any(self.resolved[line].origin is not Origin.DERIVED for line, _ in known)
            if first_hand and not missing_subtotals:
                self.resolved[identity.total] = LineValue(parts_sum, Origin.COMPUTED, sources)
            return
        if missing_subtotals:
            return  # not enough information to check this identity
        diff = total.amount - parts_sum
        all_sources = total.sources + sources
        if abs(diff) <= self.tolerance:
            if known:
                self._check(identity, True, diff, total.amount, parts_sum)
            return
        if self._reported_before(identity, total, diff, all_sources):
            return
        if identity.derive is not None and identity.derive not in self.resolved:
            coef = dict(identity.parts)[identity.derive]
            self.resolved[identity.derive] = LineValue(diff * coef, Origin.DERIVED, all_sources)
            return
        if identity.plug is not None:
            self.resolved[identity.plug] = LineValue(
                diff, Origin.PLUG, all_sources, f"closes {identity.total} to the reported total"
            )
            # With no breakdown at all the plug is the whole total: worth knowing, not alarming.
            self.issues.append(
                Issue(
                    Severity.WARNING if known else Severity.INFO,
                    f"{identity.total} is {show(diff)} more than its extracted parts; shown as "
                    f"{identity.plug}",
                    self.label,
                    identity.plug,
                )
            )
            return
        self._check(identity, False, diff, total.amount, parts_sum)
        self.issues.append(
            Issue(
                Severity.ERROR,
                f"{identity.name} fails by {show(diff)}",
                self.label,
                identity.total,
            )
        )

    def _reported_before(
        self, identity: Identity, total: LineValue, diff: Decimal, sources: tuple[str, ...]
    ) -> bool:
        """Read the total as reported before ``identity.reported_before`` when that closes it."""
        part = identity.reported_before
        value = self.resolved.get(part) if part is not None else None
        if part is None or value is None or value.amount == ZERO:
            return False
        coef = dict(identity.parts)[part]
        if abs(diff + coef * value.amount) > self.tolerance:
            return False
        amount = total.amount + coef * value.amount
        self.resolved[identity.total] = LineValue(
            amount,
            Origin.COMPUTED,
            sources,
            f"reported {show(total.amount)} is before {part}; {part} added",
        )
        self.issues.append(
            Issue(
                Severity.INFO,
                f"{identity.total} reported before {part} ({show(total.amount)}); "
                f"{part} of {show(value.amount)} added: {show(amount)}",
                self.label,
                identity.total,
            )
        )
        self._check(identity, True, ZERO, amount, amount)
        return True

    def _check(
        self, identity: Identity, passed: bool, diff: Decimal, total: Decimal, parts: Decimal
    ) -> None:
        self.checks.append(
            CheckResult(
                name=identity.name,
                passed=passed,
                difference=diff,
                detail=f"{self.label}: {identity.total} {show(total)} vs parts {show(parts)}",
            )
        )


# --- Public entry point ----------------------------------------------------------------------


def _seed_cash_links(by_year: dict[date, dict[Line, list[Figure]]], ends: Sequence[date]) -> None:
    """Opening cash of a year is the prior year's closing cash, and vice versa.

    Seeded figures rank below reported ones, so they only fill gaps (e.g. the cash balance of a
    year whose accounts are not available).
    """
    weakest = CARRIED_RANK
    for prior, year in pairwise(ends):
        for fig in by_year[year].get(Line.OPENING_CASH, []):
            by_year[prior][Line.CASH].append(
                Figure(
                    Line.CASH, prior, fig.amount, fig.source, "opening cash of next year", weakest
                )
            )
        for fig in by_year[prior].get(Line.CASH, []):
            if fig.rank != weakest:
                by_year[year][Line.OPENING_CASH].append(
                    Figure(
                        Line.OPENING_CASH,
                        year,
                        fig.amount,
                        fig.source,
                        "prior year balance sheet cash",
                        weakest,
                    )
                )


def build_historicals(
    figures: Iterable[Figure],
    year_ends: Sequence[date],
    *,
    overrides: Mapping[tuple[Line, date], Override] | None = None,
    tolerance: Decimal = TOLERANCE,
) -> Historicals:
    """Build integrated statements for ``year_ends`` (oldest first) from reported figures."""
    ends = sorted(year_ends)
    overrides = overrides or {}
    by_year: dict[date, dict[Line, list[Figure]]] = {end: defaultdict(list) for end in ends}
    for fig in figures:
        if fig.period_end in by_year:
            by_year[fig.period_end][fig.line].append(fig)
    _seed_cash_links(by_year, ends)

    years: list[FiscalYear] = []
    checks: list[CheckResult] = []
    issues: list[Issue] = []
    for end in ends:
        solver = _YearSolver(fiscal_label(end), tolerance)
        for line, figs in by_year[end].items():
            if not figs or (line, end) in overrides:
                continue
            cands, conflicts = _candidates(line, figs, tolerance)
            solver.add_candidates(line, cands)
            for f in conflicts:
                issues.append(
                    Issue(
                        Severity.WARNING,
                        f"{line}: another source reports {show(f.amount)} ({f.label})",
                        solver.label,
                        line,
                    )
                )
        for (line, at), ov in overrides.items():
            if at == end:
                solver.resolved[line] = LineValue(
                    ov.amount, Origin.OVERRIDE, (f"override:{ov.author}",), ov.reason
                )
        solver.choose_jointly()
        for identity in IDENTITIES:
            solver.apply(identity)
        solver.resolve_remaining()
        year = FiscalYear(solver.label, end, dict(solver.resolved))
        years.append(year)
        checks += solver.checks
        issues += solver.issues
        issues += _completeness_issues(year)

    checks += _opening_cash_checks(years, tolerance)
    return Historicals(tuple(years), tuple(checks), tuple(issues))


def _completeness_issues(year: FiscalYear) -> list[Issue]:
    names = {
        StatementKind.INCOME_STATEMENT: "income statement",
        StatementKind.BALANCE_SHEET: "balance sheet",
        StatementKind.CASH_FLOW: "cash flow statement",
    }
    missing = [name for kind, name in names.items() if not year.has_statement(kind)]
    if len(missing) == len(names):
        # A year no document covers (e.g. the oldest of three when only one annual report,
        # with one year of comparatives, was uploaded): a gap in the inputs, not in the model.
        return [
            Issue(
                Severity.WARNING,
                f"No statements for {year.label} in the documents: upload a report that covers it "
                "(e.g. the following year's annual report, which has it as comparatives)",
                year.label,
            )
        ]
    return [
        Issue(Severity.ERROR, f"No {name} found in the documents", year.label) for name in missing
    ]


def _opening_cash_checks(years: Sequence[FiscalYear], tolerance: Decimal) -> list[CheckResult]:
    results = []
    for prior, year in pairwise(years):
        opening, closing = year.lines.get(Line.OPENING_CASH), prior.lines.get(Line.CASH)
        if opening is None or closing is None or Origin.DERIVED in {opening.origin, closing.origin}:
            continue  # one was filled from the other: nothing to check
        diff = opening.amount - closing.amount
        results.append(
            CheckResult(
                name="opening_cash_matches_prior_year",
                passed=abs(diff) <= tolerance,
                difference=diff,
                detail=f"{year.label}: opening cash {show(opening.amount)} vs {prior.label} cash "
                f"{show(closing.amount)}",
            )
        )
    return results
