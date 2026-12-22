"""One live sheet per case: the integrated forecast and monthly budget as formulas.

This is ``fin_engine.forecast`` written as a spreadsheet: same lines, same order of steps, no
circular reference. The years sit on the left and the twelve budget months on the right; the
first forecast year is the sum of its months, and the first month opens from the last actual
balance sheet. Every row holds one formula across the months and one across the later years.

Each formula carries its value (see ``expr``), so ``mismatches`` can compare the whole sheet with
the figures a person approved before the file leaves the server.
"""

from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from agents.workbook.expr import (
    Cell,
    Expr,
    Operand,
    Range,
    both,
    divide,
    either,
    equal,
    expr,
    highest,
    if_,
    label_of_first,
    largest,
    less,
    lowest,
    rounded,
    smallest,
    text,
    total,
)
from agents.workbook.history import History
from agents.workbook.inputs import Assumptions
from agents.workbook.sheet import (
    CASE_COLOURS,
    LOOK_OF_UNIT,
    PLAIN,
    SLATE,
    SUBTOTAL,
    Book,
    Ink,
    Look,
    Sheet,
)
from agents.workbook.source import Case, ModelSource, label
from fin_engine import Line
from fin_engine.drivers import PLAUSIBLE_DAYS
from fin_engine.forecast import (
    ASSETS,
    BALANCES,
    EQUITY,
    INPUT_SPECS,
    LIABILITIES,
    MONTHS,
    FLine,
    Input,
    Statement,
    lines_of,
)

D = Decimal
F = FLine
ACTUAL, FIRST = 1, 2  # columns: the last actual year, then the forecast years
HALF = MONTHS // 2
TOTALS = frozenset(
    {
        F.GROSS_PROFIT,
        F.EBITDA,
        F.OPERATING_PROFIT,
        F.PROFIT_BEFORE_TAX,
        F.NET_INCOME,
        F.TOTAL_ASSETS,
        F.TOTAL_LIABILITIES,
        F.TOTAL_EQUITY,
        F.CASH_FROM_OPERATIONS,
        F.CASH_FROM_INVESTING,
        F.CASH_FROM_FINANCING,
        F.NET_CHANGE_IN_CASH,
        F.CLOSING_CASH,
    }
)
STATEMENTS = (
    (Statement.INCOME_STATEMENT, "Income statement"),
    (Statement.BALANCE_SHEET, "Balance sheet"),
    (Statement.CASH_FLOW, "Cash flow"),
    (Statement.MEMO, "Memo"),
)
# Workings, funding and check rows: key → label.
FUNDING_ROWS = {
    "outstanding": "New funding to date (debt + equity)",
    "unfunded": "Cash without new funding",
    "needs_funding": "Funding needed so far",
    "cash_out": "Cash would have run out",
    "runway": "Months of runway, where cash runs out",
}
WORKING_ROWS = {
    "length": "Length of the period (years)",
    "elapsed": "Months before the period",
    "budget_revenue": "Budget year revenue to spread",
    "budget_costs": "Budget year operating costs to spread",
    "revenue_ramp": "Revenue ramp",
    "revenue_weight": "Share of the year's revenue",
    "cost_ramp": "Operating cost ramp",
    "cost_weight": "Share of the year's operating costs",
    "mix": "Share of investment in intangibles",
    "investment": "Investment",
    "amortisation": "D&A on intangible assets",
    "costs": "Costs incl. D&A",
    "revenue_12m": "Revenue, last 12 months",
    "costs_12m": "Costs, last 12 months",
    "shortfall": "Cash short of the minimum",
}
CHECK_ROWS = {
    "check_balance": "Assets - liabilities - equity",
    "check_cash": "Opening cash + net change - closing cash",
    "check_match": "Cash flow closing cash - balance sheet cash",
}
# How the last actual year's lines are made of the historical ones (same name unless listed).
_FROM_HISTORY: dict[FLine, tuple[Line, ...]] = {
    F.OPERATING_COSTS: (
        Line.DISTRIBUTION_COSTS,
        Line.ADMINISTRATIVE_EXPENSES,
        Line.DEPRECIATION_AMORTISATION,
    ),
    F.OTHER_OPERATING_ITEMS: (
        Line.OTHER_OPERATING_INCOME,
        Line.EXCEPTIONAL_ITEMS,
        Line.OTHER_OPERATING_ITEMS,
    ),
    F.FINANCE_COSTS: (Line.FINANCE_INCOME, Line.FINANCE_COSTS, Line.OTHER_FINANCE_ITEMS),
    F.BORROWINGS: (Line.BORROWINGS_CURRENT, Line.BORROWINGS_NON_CURRENT),
    F.OTHER_RESERVES: (Line.OTHER_RESERVES, Line.OTHER_EQUITY),
}
# A trade balance beyond normal terms is split: the part at the first year's days moves with
# activity and the excess is held flat in the "other" line.
_TRADE = {
    F.TRADE_RECEIVABLES: (Line.TRADE_RECEIVABLES, F.REVENUE.value, Input.DEBTOR_DAYS),
    F.TRADE_PAYABLES: (Line.TRADE_PAYABLES, "costs", Input.CREDITOR_DAYS),
}
_EXCESS = {
    F.OTHER_RECEIVABLES: (F.TRADE_RECEIVABLES, Line.TRADE_RECEIVABLES, Line.OTHER_RECEIVABLES),
    F.OTHER_PAYABLES: (F.TRADE_PAYABLES, Line.TRADE_PAYABLES, Line.OTHER_PAYABLES),
}
_HELD = (
    F.INVESTMENTS,
    F.INVENTORIES,
    F.OTHER_RECEIVABLES,
    F.OTHER_ASSETS,
    F.OTHER_PAYABLES,
    F.LEASE_LIABILITIES,
    F.DEFERRED_INCOME,
    F.DEFERRED_CONSIDERATION,
    F.OTHER_LIABILITIES,
    F.SHARE_CAPITAL,
    F.SHARE_PREMIUM,
    F.OTHER_RESERVES,
)
_CENT = D("0.01")
_MISMATCH = D(1)  # one unit of currency, as in the engine's own checks


@dataclass
class CaseSheet:
    """Where everything of a case is, for the sheets that show or compare it."""

    case: Case
    name: str
    rows: Mapping[str, int]
    cells: dict[tuple[str, int], Cell] = field(default_factory=dict)
    labels: dict[int, Cell] = field(default_factory=dict)

    @property
    def years(self) -> range:
        return range(FIRST, FIRST + len(self.case.years))

    @property
    def months(self) -> range:
        start = self.years.stop + 1  # one empty column between years and months
        return range(start, start + MONTHS)

    def at(self, key: str, col: int) -> Cell:
        return self.cells[key, col]

    def across(self, key: str, cols: range) -> Range:
        return Range(tuple(self.cells[key, c] for c in cols))

    def mismatches(self) -> list[str]:
        """Lines whose formula does not give the approved figure (none, unless code drifted)."""
        out = []
        forecast = self.case.forecast
        columns = [
            *zip([ACTUAL, *self.years], forecast["columns"], strict=True),
            *zip(self.months, forecast["budget"]["months"], strict=True),
        ]
        for col, period in columns:
            for key, amount in period["values"].items():
                cell = self.cells.get((key, col))
                if cell is not None and abs(expr(cell).number - D(amount)) > _MISMATCH:
                    out.append(f"{self.name} {period['label']} {key}: {cell.value} vs {amount}")
        return out


def _layout() -> tuple[dict[str, int], list[tuple[int, str]], int]:
    """Row of every key, the section headings and the first row of the workings."""
    rows: dict[str, int] = {}
    headings: list[tuple[int, str]] = []
    row = 3
    sections: list[tuple[str, Sequence[str]]] = [
        ("Assumptions used", [f"in_{i.value}" for i in Input]),
        *((title, [line.value for line in lines_of(s)]) for s, title in STATEMENTS),
        ("Funding and runway", list(FUNDING_ROWS)),
        ("Checks (zero = ties)", list(CHECK_ROWS)),
        ("Workings", list(WORKING_ROWS)),
    ]
    workings = 0
    for title, keys in sections:
        headings.append((row, title))
        workings = row
        for key in keys:
            row += 1
            rows[key] = row
        row += 2
    return rows, headings, workings


class _Builder:
    def __init__(
        self, sheet: Sheet, out: CaseSheet, assumptions: Assumptions, history: History
    ) -> None:
        self.sheet = sheet
        self.out = out
        self.assumptions = assumptions
        self.history = history

    def put(
        self, key: str, col: int, item: Expr | Cell | Decimal, look: Look = Look.AMOUNT
    ) -> Cell:
        cell = self.sheet.put(
            self.out.rows[key], col, item, look, typed=Ink.DOCUMENT, bold=key in TOTALS
        )
        self.out.cells[key, col] = cell
        return cell

    # --- The last actual year ----------------------------------------------------------------

    def actual(self) -> None:
        period = self.out.case.forecast["columns"][0]
        year, values = period["label"], {k: D(v) for k, v in period["values"].items()}

        def of(line: FLine) -> Cell:
            return self.out.at(line, ACTUAL)

        for line in (*lines_of(Statement.INCOME_STATEMENT), *lines_of(Statement.BALANCE_SHEET)):
            if line is F.INTANGIBLE_ASSETS:  # the balance sheet starts: trade balances use costs
                self.put("costs", ACTUAL, _costs(of))
            formula = _subtotal(line, of)
            if formula is not None:
                self.put(line, ACTUAL, formula)
                continue
            self.put(line, ACTUAL, self._opening(line, year, values.get(line.value, D(0))))
        for line in (*lines_of(Statement.CASH_FLOW), F.FREE_CASH_FLOW):
            if line.value not in values:
                continue  # the documents do not print it for the actual year
            if line is F.FREE_CASH_FLOW:
                self.put(line, ACTUAL, expr(of(F.CASH_FROM_OPERATIONS)) + of(F.CASH_FROM_INVESTING))
            else:
                self.put(line, ACTUAL, self._opening(line, year, values[line.value]))
        zero = expr(0)
        self.put("outstanding", ACTUAL, expr(of(F.FUNDING_FACILITY)) + of(F.NEW_EQUITY))
        self.put("unfunded", ACTUAL, expr(of(F.CASH)) - self.out.at("outstanding", ACTUAL))
        self.put("needs_funding", ACTUAL, zero, Look.YES)
        self.put("cash_out", ACTUAL, zero, Look.YES)
        self.put(
            "check_balance",
            ACTUAL,
            expr(of(F.TOTAL_ASSETS)) - of(F.TOTAL_LIABILITIES) - of(F.TOTAL_EQUITY),
        )
        fixed = expr(of(F.INTANGIBLE_ASSETS)) + of(F.PROPERTY_PLANT_EQUIPMENT)
        by_balance = divide(of(F.INTANGIBLE_ASSETS), fixed)
        spent = [self.out.cells.get((k, ACTUAL)) for k in (F.CAPEX, F.CAPITALISED_DEVELOPMENT)]
        if spent[0] is not None and spent[1] is not None:
            capex, development = spent[0], spent[1]
            split = divide(development, expr(capex) + development)
            by_balance = if_(both(less(capex, 0), less(development, 0)), split, by_balance)
        self.put("mix", ACTUAL, by_balance, Look.PERCENT)

    def _opening(self, line: FLine, year: str, amount: Decimal) -> Expr | Decimal:
        """A link to the historicals when they give this amount, else the approved number."""
        found = self._linked(line, year)
        return found if found is not None and abs(found.number - amount) < _CENT else amount

    def _linked(self, line: FLine, year: str) -> Expr | None:
        def sum_of(*lines: Line) -> Expr | None:
            cells = [c for x in lines if (c := self.history.get((year, x))) is not None]
            if not cells:
                return None
            out = expr(cells[0])
            for cell in cells[1:]:
                out = out + cell
            return out

        if line is F.DEPRECIATION_AMORTISATION:
            charge = sum_of(Line.DEPRECIATION_AMORTISATION)
            return None if charge is None else -charge
        if line in _TRADE:
            return self._trade_opening(line, year)
        if line in _EXCESS:
            trade, whole, other = _EXCESS[line]
            both_lines = sum_of(whole, other)
            if both_lines is None or (year, whole) not in self.history:
                return both_lines
            return both_lines - self.out.at(trade, ACTUAL)
        if line in _FROM_HISTORY:
            return sum_of(*_FROM_HISTORY[line])
        return sum_of(Line(line.value)) if line.value in set(Line) else None

    def _trade_opening(self, line: FLine, year: str) -> Expr | None:
        """The trade balance to start from: the reported one, or its part within normal terms."""
        whole, activity_key, days = _TRADE[line]
        balance = self.history.get((year, whole))
        if balance is None:
            return None
        activity, terms = self.out.at(activity_key, ACTUAL), self._in(days, FIRST)
        normal = largest(PLAUSIBLE_DAYS, terms) / 365 * activity
        beyond = both(less(0, activity), less(normal, balance))
        return if_(beyond, rounded(_by_days(terms, activity)), balance)

    # --- Inputs ------------------------------------------------------------------------------

    def inputs(self) -> None:
        for key in Input:
            look = LOOK_OF_UNIT[INPUT_SPECS[key].unit.value]
            row = self.assumptions.values[self.out.case.name, key.value]
            for col, cell in zip(self.out.years, row, strict=True):
                self.put(f"in_{key.value}", col, cell, look)
            for col in self.out.months:
                self.put(f"in_{key.value}", col, self.out.at(f"in_{key.value}", FIRST), look)

    def _in(self, key: Input, col: int) -> Cell:
        return self.out.at(f"in_{key.value}", col)

    # --- Budget shape ------------------------------------------------------------------------

    def budget_shape(self) -> None:
        """How the first year's revenue and costs are spread over its months."""
        out, months = self.out, self.out.months
        for key, line, growth in (
            ("budget_revenue", F.REVENUE, Input.REVENUE_GROWTH),
            ("budget_costs", F.OPERATING_COSTS, Input.OPEX_GROWTH),
        ):
            self.put(key, FIRST, _grown(out.at(line, ACTUAL), self._in(growth, FIRST)))
        for ramp, growth in (
            ("revenue_ramp", Input.REVENUE_GROWTH),
            ("cost_ramp", Input.OPEX_GROWTH),
        ):
            for i, col in enumerate(months):
                rate = self._in(growth, col)
                step = (expr(1) + rate) ** (expr(i) / MONTHS)
                self.put(ramp, col, if_(less(-1, rate), step, 1), Look.FACTOR)
        share = self.assumptions.h1_share
        halves = (months[:HALF], months[HALF:])
        for i, col in enumerate(months):
            ramp_now = out.at("revenue_ramp", col)
            if share is None:
                weight = expr(ramp_now) / total(out.across("revenue_ramp", months))
            else:
                part = expr(share) if i < HALF else expr(1) - share
                half = out.across("revenue_ramp", halves[i // HALF])
                weight = part * ramp_now / total(half)
            self.put("revenue_weight", col, weight, Look.PERCENT)
            cost_weight = expr(out.at("cost_ramp", col)) / total(out.across("cost_ramp", months))
            self.put("cost_weight", col, cost_weight, Look.PERCENT)

    # --- One period --------------------------------------------------------------------------

    def period(self, col: int, prior: int, *, month: int | None = None) -> None:
        """A budget month (``month`` counts from 0) or a year after the first."""
        at = _At(self.out, col, prior, month)
        put = self.put
        put("length", col, expr(1) if month is None else expr(1) / MONTHS, Look.FACTOR)
        elapsed = expr(MONTHS * (col - FIRST)) if month is None else expr(month)
        put("elapsed", col, elapsed, Look.GENERAL)
        self._income_statement(at)
        self._workings(at)
        self._cash_before_funding(at)
        self._funding(at)
        self._balance_sheet(at)
        self._runway(at)
        self.checks(col)

    def _income_statement(self, at: "_At") -> None:
        """The profit and loss of the period."""
        col = at.col
        out = self.out
        put = self.put
        now = at.now
        was = at.was
        rate = at.rate
        month = at.month
        length = now("length")
        if month is not None:
            put(F.REVENUE, col, expr(out.at("budget_revenue", FIRST)) * now("revenue_weight"))
        else:
            put(F.REVENUE, col, _grown(was(F.REVENUE), rate(Input.REVENUE_GROWTH)))
        put(F.COST_OF_SALES, col, -((expr(1) - rate(Input.GROSS_MARGIN)) * now(F.REVENUE)))
        put(F.GROSS_PROFIT, col, _must(_subtotal(F.GROSS_PROFIT, now)))
        if month is not None:
            put(F.OPERATING_COSTS, col, expr(out.at("budget_costs", FIRST)) * now("cost_weight"))
        else:
            put(F.OPERATING_COSTS, col, _grown(was(F.OPERATING_COSTS), rate(Input.OPEX_GROWTH)))
        put(F.EBITDA, col, _must(_subtotal(F.EBITDA, now)))
        fixed = expr(was(F.INTANGIBLE_ASSETS)) + was(F.PROPERTY_PLANT_EQUIPMENT)
        put(
            F.DEPRECIATION_AMORTISATION,
            col,
            -(expr(rate(Input.DA_TO_FIXED_ASSETS)) * length * fixed),
        )
        put(F.OTHER_OPERATING_ITEMS, col, expr(0))
        put(F.OPERATING_PROFIT, col, _must(_subtotal(F.OPERATING_PROFIT, now)))
        put(F.FINANCE_COSTS, col, -(expr(rate(Input.FINANCE_COSTS)) * length))
        interest = expr(rate(Input.FUNDING_INTEREST_RATE)) * length * was(F.FUNDING_FACILITY)
        put(F.FUNDING_INTEREST, col, -interest)
        put(F.PROFIT_BEFORE_TAX, col, _must(_subtotal(F.PROFIT_BEFORE_TAX, now)))
        put(F.TAX, col, -(expr(rate(Input.TAX_RATE)) * now(F.PROFIT_BEFORE_TAX)))
        put(F.NET_INCOME, col, _must(_subtotal(F.NET_INCOME, now)))

    def _workings(self, at: "_At") -> None:
        """What the balance sheet and the budget's trailing twelve months need."""
        col = at.col
        out = self.out
        put = self.put
        now = at.now
        was = at.was
        rate = at.rate
        month = at.month
        fixed = expr(was(F.INTANGIBLE_ASSETS)) + was(F.PROPERTY_PLANT_EQUIPMENT)
        put("investment", col, expr(rate(Input.INVESTMENT_TO_REVENUE)) * now(F.REVENUE))
        amortised = expr(now(F.DEPRECIATION_AMORTISATION)) * divide(was(F.INTANGIBLE_ASSETS), fixed)
        put("amortisation", col, amortised)
        put("costs", col, _costs(now))
        for window, key, last_year in (
            ("revenue_12m", F.REVENUE, out.at(F.REVENUE, ACTUAL)),
            ("costs_12m", "costs", out.at("costs", ACTUAL)),
        ):
            item = expr(now(key))
            if month is not None:
                left = expr(MONTHS - 1 - month) / MONTHS  # of last year, still in the window
                so_far = total(out.across(key, range(out.months.start, col + 1)))
                item = so_far + left * last_year
            put(window, col, item)

    def _cash_before_funding(self, at: "_At") -> None:
        """The cash flow up to the point where funding is decided."""
        col = at.col
        out = self.out
        put = self.put
        now = at.now
        was = at.was
        rate = at.rate
        length = now("length")
        put(F.CF_NET_INCOME, col, expr(now(F.NET_INCOME)))
        put(F.CF_DEPRECIATION_AMORTISATION, col, -expr(now(F.DEPRECIATION_AMORTISATION)))
        put(F.TRADE_RECEIVABLES, col, _by_days(rate(Input.DEBTOR_DAYS), now("revenue_12m")))
        put(F.TRADE_PAYABLES, col, _by_days(rate(Input.CREDITOR_DAYS), now("costs_12m")))
        put(
            F.CHANGE_IN_RECEIVABLES,
            col,
            expr(was(F.TRADE_RECEIVABLES)) - now(F.TRADE_RECEIVABLES),
        )
        put(F.CHANGE_IN_PAYABLES, col, expr(now(F.TRADE_PAYABLES)) - was(F.TRADE_PAYABLES))
        first, last = out.rows[F.CF_NET_INCOME], out.rows[F.CHANGE_IN_PAYABLES]
        put(F.CASH_FROM_OPERATIONS, col, total(self._rows(col, first, last)))
        mix = out.at("mix", ACTUAL)
        put(F.CAPEX, col, -(expr(now("investment")) * (expr(1) - mix)))
        put(F.CAPITALISED_DEVELOPMENT, col, -(expr(now("investment")) * mix))
        put(F.CASH_FROM_INVESTING, col, expr(now(F.CAPEX)) + now(F.CAPITALISED_DEVELOPMENT))
        repaid = smallest(was(F.BORROWINGS), expr(rate(Input.DEBT_REPAYMENT)) * length)
        put(F.REPAYMENT_BORROWINGS, col, -repaid)
        put(F.OPENING_CASH, col, expr(was(F.CASH)))
        put(F.FREE_CASH_FLOW, col, expr(now(F.CASH_FROM_OPERATIONS)) + now(F.CASH_FROM_INVESTING))
        put(
            F.CASH_BEFORE_FUNDING,
            col,
            expr(now(F.OPENING_CASH)) + now(F.FREE_CASH_FLOW) + now(F.REPAYMENT_BORROWINGS),
        )

    def _funding(self, at: "_At") -> None:
        """New equity and debt keep the minimum cash; a surplus repays the debt."""
        col = at.col
        put = self.put
        now = at.now
        was = at.was
        rate = at.rate
        minimum, before = rate(Input.MINIMUM_CASH), now(F.CASH_BEFORE_FUNDING)
        put("shortfall", col, largest(0, expr(minimum) - before))
        put(F.EQUITY_RAISED, col, expr(rate(Input.EQUITY_FUNDING_SHARE)) * now("shortfall"))
        surplus = largest(0, expr(before) - minimum)
        put(
            F.FUNDING_DRAWN,
            col,
            expr(now("shortfall"))
            - now(F.EQUITY_RAISED)
            - smallest(was(F.FUNDING_FACILITY), surplus),
        )
        put(
            F.CASH_FROM_FINANCING,
            col,
            expr(now(F.REPAYMENT_BORROWINGS)) + now(F.FUNDING_DRAWN) + now(F.EQUITY_RAISED),
        )
        put(
            F.NET_CHANGE_IN_CASH,
            col,
            expr(now(F.CASH_FROM_OPERATIONS))
            + now(F.CASH_FROM_INVESTING)
            + now(F.CASH_FROM_FINANCING),
        )
        put(F.CLOSING_CASH, col, expr(now(F.OPENING_CASH)) + now(F.NET_CHANGE_IN_CASH))

    def _balance_sheet(self, at: "_At") -> None:
        """Closing balances from the opening ones and the period's flows."""
        col = at.col
        put = self.put
        now = at.now
        was = at.was
        before = now(F.CASH_BEFORE_FUNDING)
        put(
            F.INTANGIBLE_ASSETS,
            col,
            expr(was(F.INTANGIBLE_ASSETS)) - now(F.CAPITALISED_DEVELOPMENT) + now("amortisation"),
        )
        put(
            F.PROPERTY_PLANT_EQUIPMENT,
            col,
            expr(was(F.PROPERTY_PLANT_EQUIPMENT))
            - now(F.CAPEX)
            + now(F.DEPRECIATION_AMORTISATION)
            - now("amortisation"),
        )
        for line in _HELD:
            put(line, col, expr(was(line)))
        put(F.CASH, col, expr(before) + now(F.FUNDING_DRAWN) + now(F.EQUITY_RAISED))
        put(F.BORROWINGS, col, expr(was(F.BORROWINGS)) + now(F.REPAYMENT_BORROWINGS))
        put(F.FUNDING_FACILITY, col, expr(was(F.FUNDING_FACILITY)) + now(F.FUNDING_DRAWN))
        put(F.RETAINED_EARNINGS, col, expr(was(F.RETAINED_EARNINGS)) + now(F.NET_INCOME))
        put(F.NEW_EQUITY, col, expr(was(F.NEW_EQUITY)) + now(F.EQUITY_RAISED))
        for line in (F.TOTAL_ASSETS, F.TOTAL_LIABILITIES, F.TOTAL_EQUITY):
            put(line, col, _must(_subtotal(line, now)))

    def _runway(self, at: "_At") -> None:
        """When cash would reach zero without new funding, at an even burn."""
        col = at.col
        put = self.put
        now = at.now
        was = at.was
        length = now("length")
        put("outstanding", col, expr(now(F.FUNDING_FACILITY)) + now(F.NEW_EQUITY))
        put("unfunded", col, expr(now(F.CASH)) - now("outstanding"))
        raised = either(less(0, now(F.FUNDING_DRAWN)), less(0, now(F.EQUITY_RAISED)))
        needs = either(equal(was("needs_funding"), 1), raised)
        put("needs_funding", col, if_(needs, 1, 0), Look.YES)
        out_now = either(equal(was("cash_out"), 1), less(now("unfunded"), 0))
        put("cash_out", col, if_(out_now, 1, 0), Look.YES)
        crosses = both(equal(was("cash_out"), 0), equal(now("cash_out"), 1))
        start = largest(0, was("unfunded"))
        lasted = divide(start, start - now("unfunded")) * length * MONTHS
        put("runway", col, if_(crosses, expr(now("elapsed")) + lasted, 0), Look.FACTOR)

    def _rows(self, col: int, first: int, last: int) -> Range:
        by_row = {c.row: c for (_, at), c in self.out.cells.items() if at == col}
        return Range(tuple(by_row[r] for r in range(first, last + 1)))

    def checks(self, col: int) -> None:
        def now(key: str) -> Cell:
            return self.out.at(key, col)

        self.put(
            "check_balance",
            col,
            expr(now(F.TOTAL_ASSETS)) - now(F.TOTAL_LIABILITIES) - now(F.TOTAL_EQUITY),
        )
        self.put(
            "check_cash",
            col,
            expr(now(F.OPENING_CASH)) + now(F.NET_CHANGE_IN_CASH) - now(F.CLOSING_CASH),
        )
        self.put("check_match", col, expr(now(F.CLOSING_CASH)) - now(F.CASH))

    # --- The budget year ---------------------------------------------------------------------

    def budget_year(self) -> None:
        """The first forecast year: its months added up, or their last balance."""
        out, months = self.out, self.out.months
        last = months[-1]
        for line in FLine:
            if line is F.OPENING_CASH:
                item = expr(out.at(line, months[0]))
            elif line is F.CASH_BEFORE_FUNDING:
                item = (
                    expr(out.at(F.CASH, FIRST))
                    - out.at(F.FUNDING_DRAWN, FIRST)
                    - out.at(F.EQUITY_RAISED, FIRST)
                )
            elif line in BALANCES:
                item = expr(out.at(line, last))
            else:
                item = total(out.across(line, months))
            self.put(line, FIRST, item)
        for key in ("outstanding", "unfunded"):
            self.put(key, FIRST, expr(out.at(key, last)))
        for key in ("needs_funding", "cash_out"):
            self.put(key, FIRST, expr(out.at(key, last)), Look.YES)
        self.put("runway", FIRST, total(out.across("runway", months)), Look.FACTOR)
        self.checks(FIRST)


@dataclass(frozen=True, slots=True)
class _At:
    """A period being built: its column, the one before it and, in the budget, its month."""

    out: CaseSheet
    col: int
    prior: int
    month: int | None

    def now(self, key: str) -> Cell:
        return self.out.at(key, self.col)

    def was(self, key: str) -> Cell:
        return self.out.at(key, self.prior)

    def rate(self, key: Input) -> Cell:
        return self.out.at(f"in_{key.value}", self.col)


def _must(item: Expr | None) -> Expr:
    assert item is not None  # noqa: S101 - every total has a formula
    return item


def _grown(base: Operand, growth: Operand) -> Expr:
    return expr(base) * (expr(1) + growth)


def _by_days(days: Operand, activity: Operand) -> Expr:
    return expr(days) / 365 * activity


def _costs(of: Callable[[FLine], Cell]) -> Expr:
    return -(expr(of(F.COST_OF_SALES)) + of(F.OPERATING_COSTS) + of(F.DEPRECIATION_AMORTISATION))


_STEPS: dict[FLine, tuple[FLine, ...]] = {
    F.GROSS_PROFIT: (F.REVENUE, F.COST_OF_SALES),
    F.EBITDA: (F.GROSS_PROFIT, F.OPERATING_COSTS),
    F.OPERATING_PROFIT: (F.EBITDA, F.DEPRECIATION_AMORTISATION, F.OTHER_OPERATING_ITEMS),
    F.PROFIT_BEFORE_TAX: (F.OPERATING_PROFIT, F.FINANCE_COSTS, F.FUNDING_INTEREST),
    F.NET_INCOME: (F.PROFIT_BEFORE_TAX, F.TAX),
    F.TOTAL_ASSETS: ASSETS,
    F.TOTAL_LIABILITIES: LIABILITIES,
    F.TOTAL_EQUITY: EQUITY,
}


def _subtotal(line: FLine, of: Callable[[FLine], Cell]) -> Expr | None:
    parts = _STEPS.get(line)
    return None if parts is None else total(Range(tuple(of(p) for p in parts)))


def write(
    book: Book, source: ModelSource, case: Case, assumptions: Assumptions, history: History
) -> CaseSheet:
    rows, headings, workings = _layout()
    sheet = book.sheet(case.label, tab=CASE_COLOURS[case.name])
    out = CaseSheet(case, case.label, rows)
    last_col = out.months[-1]
    sheet.raw.set_column(0, 0, 42)
    sheet.raw.set_column(ACTUAL, out.years[-1], 13)
    sheet.raw.set_column(out.years.stop, out.years.stop, 3)
    sheet.raw.set_column(out.months[0], last_col, 12)
    sheet.title(
        f"{case.label} case: live model",
        f"{source.currency}. Every forecast cell is a formula; change inputs in Assumptions. "
        "The budget year is the sum of the months on the right.",
    )
    forecast = case.forecast
    periods: Iterator[tuple[int, str]] = iter(
        [
            (ACTUAL, f"{forecast['columns'][0]['label']} actual"),
            *zip(out.years, case.years, strict=True),
            *zip(
                out.months,
                (_month(m["end"]) for m in forecast["budget"]["months"]),
                strict=True,
            ),
        ]
    )
    names = dict(periods)
    for n, (row, title) in enumerate(headings):
        fill = CASE_COLOURS[case.name]
        sheet.header(row, 0, [title], fill=fill, right=False)
        for col, name in names.items():
            sheet.header(row, col, [name], fill=SLATE if col == ACTUAL else fill)
        if n == 0:
            out.labels = {c: Cell(out.name, row, c, name) for c, name in names.items()}
    named = {**FUNDING_ROWS, **WORKING_ROWS, **CHECK_ROWS}
    for key, row in rows.items():
        shown = named.get(key) or label(key.removeprefix("in_"))
        sheet.text(row, 0, shown, SUBTOTAL if key in TOTALS else PLAIN)
        if row > workings:
            sheet.raw.set_row(row, None, None, {"level": 1})

    build = _Builder(sheet, out, assumptions, history)
    build.inputs()
    build.actual()
    build.budget_shape()
    for i, col in enumerate(out.months):
        build.period(col, out.months[i - 1] if i else ACTUAL, month=i)
    build.budget_year()
    for col in out.years[1:]:
        build.period(col, col - 1)
    for key, row in rows.items():
        for col in names:
            if (key, col) not in out.cells:
                sheet.blank(row, col, bold=key in TOTALS)
    sheet.raw.freeze_panes(headings[0][0] + 1, 1)
    return out


def _month(end: str) -> str:
    return f"{date.fromisoformat(end):%b %Y}"


# --- What the summary shows of a case ---------------------------------------------------------


def outcome(case: CaseSheet) -> dict[str, Expr]:
    """The figures a CFO compares across cases, as formulas on the case's sheet."""
    last = case.years[-1]
    revenue, ebitda = case.at(F.REVENUE, last), case.at(F.EBITDA, last)

    def over_plan(key: str) -> tuple[Range, Range]:
        return case.across(key, case.years), case.across(key, case.months)

    def first_period(flags: str) -> Expr:
        def named(cols: range) -> Expr:
            return label_of_first(
                Range(tuple(case.labels[c] for c in cols)), case.across(flags, cols)
            )

        by_year = if_(equal(case.at(flags, last), 1), named(case.years), text("Not in the plan"))
        return if_(equal(case.at(flags, case.months[-1]), 1), named(case.months), by_year)

    never_out = equal(case.at("cash_out", last), 0)
    return {
        "revenue": expr(revenue),
        "ebitda": expr(ebitda),
        "ebitda_margin": divide(ebitda, revenue),
        "net_income": expr(case.at(F.NET_INCOME, last)),
        "peak_funding": highest(*over_plan("outstanding")),
        "equity_raised": expr(case.at(F.NEW_EQUITY, last)),
        "peak_debt": highest(*over_plan(F.FUNDING_FACILITY)),
        "first_funding_period": first_period("needs_funding"),
        "cash_out_period": first_period("cash_out"),
        "runway_months": if_(
            never_out, text("Beyond the plan"), total(case.across("runway", case.years))
        ),
    }


def worst_difference(case: CaseSheet, key: str) -> Expr:
    """The largest absolute difference of a check row, over the years and the budget months."""
    ranges = (case.across(key, case.years), case.across(key, case.months))
    return largest(highest(*ranges), -lowest(*ranges))
