"""Five-year forecast and monthly budget: an integrated P&L, balance sheet and cash flow.

The engine starts from the closing position of the last historical year and one value per
forecast year for each input (drivers from the assumptions stage, forecast policies and people's
overrides). It only does arithmetic; choosing an assumption is never its job.

The first forecast year is the budget: it is built month by month and its annual column is the
sum of its months, so the budget and the plan cannot disagree. Later years are annual.

Mechanics of each period:

- revenue grows at ``revenue_growth``; cost of sales follows from ``gross_margin``;
- operating costs (cash costs, excluding D&A) grow at ``opex_growth``;
- investment is ``investment_to_revenue`` x revenue, split between capex and capitalised
  development in the last actual year's mix; D&A is ``da_to_fixed_assets`` x opening fixed
  assets, allocated pro rata between intangibles and property, plant and equipment;
- trade receivables and payables follow debtor and creditor days on trailing-twelve-month
  revenue and costs (costs include D&A, as in the historical KPI);
- ``finance_costs`` is a yearly amount; interest on the funding facility is charged on its
  opening balance (no circular reference);
- tax is ``-tax_rate x profit before tax`` (a positive rate on a loss is a credit, as for R&D
  tax credits) and is settled in the period;
- existing borrowings are repaid by ``debt_repayment`` a year (by default the part due within
  one year at the last year end, i.e. the same instalment every year) until they are cleared;
- lines without a driver (inventories, other receivables and payables, leases, deferred income
  and deferred acquisition consideration, share capital and reserves) are held at their closing
  value; other operating income and exceptional items are not forecast;
- when cash would fall below ``minimum_cash``, the shortfall is funded: ``equity_funding_share``
  of it is raised as new equity and the rest drawn on a debt facility, which later surpluses
  repay (equity is not bought back). Cash never goes negative silently: the peak of funding
  outstanding (facility plus new equity) is the funding need, and the month cash would reach
  zero without it ends the cash runway.

Sign convention as in the historicals: P&L lines are signed contributions to profit, assets and
liabilities are positive, equity and cash flows keep their sign.
"""

import calendar
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from enum import StrEnum

from fin_engine.checks import CheckResult
from fin_engine.drivers import (
    DRIVER_SPECS,
    PLAUSIBLE_DAYS,
    DriverKey,
    Target,
    Unit,
    format_value,
)
from fin_engine.historicals import (
    FiscalYear,
    Issue,
    Line,
    Override,
    Severity,
    fiscal_label,
    show,
)
from fin_engine.kpis import DAYS_IN_YEAR, Kpi, year_kpis
from fin_engine.money import TOLERANCE

ZERO = Decimal(0)
ONE = Decimal(1)
MONTHS = 12
FORECAST_YEARS = 5
RAMP_PRECISION = Decimal("0.0001")  # a ramped ratio to 0.01 pp
# Stated policies used when no one has set the value (both flagged as defaults for review).
DEFAULT_FUNDING_RATE = Decimal("0.10")  # unsecured growth debt; equity has no interest line
DEFAULT_BUFFER_MONTHS = 1  # minimum cash: one month of operating costs
# A loss-making company funds its losses with equity: lenders do not lend against losses, and
# debt would leave equity negative. Debt is one override away (0%).
DEFAULT_EQUITY_SHARE = ONE


class ForecastError(ValueError):
    """The inputs cannot produce a forecast (e.g. no revenue or balance sheet in the last year)."""


class Input(StrEnum):
    """What the forecast runs on: the drivers it uses and two funding policies."""

    REVENUE_GROWTH = DriverKey.REVENUE_GROWTH.value
    GROSS_MARGIN = DriverKey.GROSS_MARGIN.value
    OPEX_GROWTH = DriverKey.OPEX_GROWTH.value
    INVESTMENT_TO_REVENUE = DriverKey.INVESTMENT_TO_REVENUE.value
    DA_TO_FIXED_ASSETS = DriverKey.DA_TO_FIXED_ASSETS.value
    DEBTOR_DAYS = DriverKey.DEBTOR_DAYS.value
    CREDITOR_DAYS = DriverKey.CREDITOR_DAYS.value
    TAX_RATE = DriverKey.TAX_RATE.value
    FINANCE_COSTS = DriverKey.FINANCE_COSTS.value
    MINIMUM_CASH = "minimum_cash"
    FUNDING_INTEREST_RATE = "funding_interest_rate"
    EQUITY_FUNDING_SHARE = "equity_funding_share"
    DEBT_REPAYMENT = "debt_repayment"


@dataclass(frozen=True, slots=True)
class InputSpec:
    unit: Unit
    description: str
    minimum: Decimal
    maximum: Decimal


def _driver_spec(key: DriverKey) -> InputSpec:
    spec = DRIVER_SPECS[key]
    return InputSpec(spec.unit, spec.description, spec.minimum, spec.maximum)


# Inputs that are drivers of the assumptions stage, under the same key.
DRIVER_INPUTS: dict[Input, DriverKey] = {
    i: DriverKey(i.value) for i in Input if i.value in {k.value for k in DriverKey}
}
INPUT_SPECS: dict[Input, InputSpec] = {
    **{i: _driver_spec(k) for i, k in DRIVER_INPUTS.items()},
    Input.MINIMUM_CASH: InputSpec(
        Unit.AMOUNT,
        "Cash buffer kept at every period end; shortfalls draw the funding facility",
        ZERO,
        Decimal(10**12),
    ),
    Input.FUNDING_INTEREST_RATE: InputSpec(
        Unit.RATIO, "Annual interest on the debt funding facility", ZERO, ONE
    ),
    Input.EQUITY_FUNDING_SHARE: InputSpec(
        Unit.RATIO,
        "Share of each cash shortfall raised as new equity (100%) rather than debt (0%)",
        ZERO,
        ONE,
    ),
    Input.DEBT_REPAYMENT: InputSpec(
        Unit.AMOUNT,
        "Existing borrowings repaid each year, until they are cleared",
        ZERO,
        Decimal(10**12),
    ),
}


class InputOrigin(StrEnum):
    DRIVER = "driver"  # the approved driver of the assumptions stage
    DEFAULT = "default"  # no driver: a stated fallback, flagged for review
    OVERRIDE = "override"  # typed by a person for this forecast
    SCENARIO = "scenario"  # the base value moved by a scenario's stated adjustment
    RAMP = "ramp"  # climbs evenly from the driver to a cited management target


@dataclass(frozen=True, slots=True)
class InputValue:
    value: Decimal
    origin: InputOrigin
    note: str = ""
    override: Override | None = None


@dataclass(frozen=True, slots=True)
class ForecastInputs:
    """One value per forecast year for every input; ``h1_revenue_share`` shapes the budget."""

    years: tuple[str, ...]
    values: Mapping[Input, tuple[InputValue, ...]]
    h1_revenue_share: Decimal | None = None

    def at(self, key: Input, year: int) -> Decimal:
        return self.values[key][year].value


# --- Lines -----------------------------------------------------------------------------------


class Statement(StrEnum):
    INCOME_STATEMENT = "income_statement"
    BALANCE_SHEET = "balance_sheet"
    CASH_FLOW = "cash_flow"
    MEMO = "memo"


class FLine(StrEnum):
    # Income statement
    REVENUE = "revenue"
    COST_OF_SALES = "cost_of_sales"
    GROSS_PROFIT = "gross_profit"
    OPERATING_COSTS = "operating_costs"  # cash costs, excluding D&A
    EBITDA = "ebitda"
    DEPRECIATION_AMORTISATION = "depreciation_amortisation"
    OTHER_OPERATING_ITEMS = "other_operating_items"  # actuals only: other income, exceptionals
    OPERATING_PROFIT = "operating_profit"
    FINANCE_COSTS = "finance_costs"  # net of finance income in the actual year
    FUNDING_INTEREST = "funding_interest"
    PROFIT_BEFORE_TAX = "profit_before_tax"
    TAX = "tax"
    NET_INCOME = "net_income"
    # Balance sheet
    INTANGIBLE_ASSETS = "intangible_assets"
    PROPERTY_PLANT_EQUIPMENT = "property_plant_equipment"
    INVESTMENTS = "investments"
    INVENTORIES = "inventories"
    TRADE_RECEIVABLES = "trade_receivables"
    OTHER_RECEIVABLES = "other_receivables"
    OTHER_ASSETS = "other_assets"
    CASH = "cash"
    TOTAL_ASSETS = "total_assets"
    TRADE_PAYABLES = "trade_payables"
    OTHER_PAYABLES = "other_payables"
    BORROWINGS = "borrowings"
    LEASE_LIABILITIES = "lease_liabilities"
    DEFERRED_INCOME = "deferred_income"
    DEFERRED_CONSIDERATION = "deferred_consideration"
    OTHER_LIABILITIES = "other_liabilities"
    FUNDING_FACILITY = "funding_facility"  # debt drawn to cover shortfalls
    TOTAL_LIABILITIES = "total_liabilities"
    SHARE_CAPITAL = "share_capital"
    SHARE_PREMIUM = "share_premium"
    RETAINED_EARNINGS = "retained_earnings"
    OTHER_RESERVES = "other_reserves"
    NEW_EQUITY = "new_equity"  # shares issued to cover shortfalls (cumulative)
    TOTAL_EQUITY = "total_equity"
    # Cash flow (indirect)
    CF_NET_INCOME = "cf_net_income"
    CF_DEPRECIATION_AMORTISATION = "cf_depreciation_amortisation"
    CHANGE_IN_RECEIVABLES = "change_in_receivables"
    CHANGE_IN_PAYABLES = "change_in_payables"
    CASH_FROM_OPERATIONS = "cash_from_operations"
    CAPEX = "capex"
    CAPITALISED_DEVELOPMENT = "capitalised_development"
    CASH_FROM_INVESTING = "cash_from_investing"
    REPAYMENT_BORROWINGS = "repayment_borrowings"  # existing borrowings
    FUNDING_DRAWN = "funding_drawn"  # debt facility, net of repayments
    EQUITY_RAISED = "equity_raised"
    CASH_FROM_FINANCING = "cash_from_financing"
    NET_CHANGE_IN_CASH = "net_change_in_cash"
    OPENING_CASH = "opening_cash"
    CLOSING_CASH = "closing_cash"
    # Memo
    FREE_CASH_FLOW = "free_cash_flow"
    CASH_BEFORE_FUNDING = "cash_before_funding"


_IS = (
    FLine.REVENUE,
    FLine.COST_OF_SALES,
    FLine.GROSS_PROFIT,
    FLine.OPERATING_COSTS,
    FLine.EBITDA,
    FLine.DEPRECIATION_AMORTISATION,
    FLine.OTHER_OPERATING_ITEMS,
    FLine.OPERATING_PROFIT,
    FLine.FINANCE_COSTS,
    FLine.FUNDING_INTEREST,
    FLine.PROFIT_BEFORE_TAX,
    FLine.TAX,
    FLine.NET_INCOME,
)
ASSETS = (
    FLine.INTANGIBLE_ASSETS,
    FLine.PROPERTY_PLANT_EQUIPMENT,
    FLine.INVESTMENTS,
    FLine.INVENTORIES,
    FLine.TRADE_RECEIVABLES,
    FLine.OTHER_RECEIVABLES,
    FLine.OTHER_ASSETS,
    FLine.CASH,
)
LIABILITIES = (
    FLine.TRADE_PAYABLES,
    FLine.OTHER_PAYABLES,
    FLine.BORROWINGS,
    FLine.LEASE_LIABILITIES,
    FLine.DEFERRED_INCOME,
    FLine.DEFERRED_CONSIDERATION,
    FLine.OTHER_LIABILITIES,
    FLine.FUNDING_FACILITY,
)
EQUITY = (
    FLine.SHARE_CAPITAL,
    FLine.SHARE_PREMIUM,
    FLine.RETAINED_EARNINGS,
    FLine.OTHER_RESERVES,
    FLine.NEW_EQUITY,
)
_BS: tuple[FLine, ...] = (
    *ASSETS,
    FLine.TOTAL_ASSETS,
    *LIABILITIES,
    FLine.TOTAL_LIABILITIES,
    *EQUITY,
    FLine.TOTAL_EQUITY,
)
_CF = (
    FLine.CF_NET_INCOME,
    FLine.CF_DEPRECIATION_AMORTISATION,
    FLine.CHANGE_IN_RECEIVABLES,
    FLine.CHANGE_IN_PAYABLES,
    FLine.CASH_FROM_OPERATIONS,
    FLine.CAPEX,
    FLine.CAPITALISED_DEVELOPMENT,
    FLine.CASH_FROM_INVESTING,
    FLine.REPAYMENT_BORROWINGS,
    FLine.FUNDING_DRAWN,
    FLine.EQUITY_RAISED,
    FLine.CASH_FROM_FINANCING,
    FLine.NET_CHANGE_IN_CASH,
    FLine.OPENING_CASH,
    FLine.CLOSING_CASH,
)
STATEMENT_OF: dict[FLine, Statement] = {
    **dict.fromkeys(_IS, Statement.INCOME_STATEMENT),
    **dict.fromkeys(_BS, Statement.BALANCE_SHEET),
    **dict.fromkeys(_CF, Statement.CASH_FLOW),
    FLine.FREE_CASH_FLOW: Statement.MEMO,
    FLine.CASH_BEFORE_FUNDING: Statement.MEMO,
}
# Balances: a period's value is its closing value (the rest are flows that add up over time).
BALANCES = frozenset((*_BS, FLine.OPENING_CASH, FLine.CLOSING_CASH, FLine.CASH_BEFORE_FUNDING))
_OPENING_ONLY = frozenset({FLine.OPENING_CASH})


@dataclass(frozen=True, slots=True)
class ForecastPeriod:
    label: str
    start: date
    end: date
    values: Mapping[FLine, Decimal]

    def __getitem__(self, line: FLine) -> Decimal:
        return self.values.get(line, ZERO)


@dataclass(frozen=True, slots=True)
class FundingSummary:
    """Cash runway and funding need: the inputs of the scenarios stage."""

    lowest_unfunded_cash: Decimal  # lowest period-end cash had nothing been drawn
    lowest_unfunded_cash_period: str
    peak_funding: Decimal  # largest funding outstanding: debt facility plus new equity
    peak_funding_period: str | None
    first_funding_period: str | None  # first period that needs funding (cash < minimum)
    runway_months: Decimal | None  # months until cash would reach zero; None when it never does
    cash_out_period: str | None = None  # the period in which cash would reach zero
    equity_raised: Decimal = ZERO  # new equity issued over the forecast
    peak_debt: Decimal = ZERO  # largest debt facility balance


@dataclass(frozen=True, slots=True)
class Forecast:
    actual: ForecastPeriod  # last historical year on the forecast's lines
    years: tuple[ForecastPeriod, ...]
    months: tuple[ForecastPeriod, ...]  # the budget: months of the first forecast year
    inputs: ForecastInputs
    funding: FundingSummary
    checks: tuple[CheckResult, ...]
    issues: tuple[Issue, ...]

    @property
    def passed(self) -> bool:
        return all(c.passed for c in self.checks)


# --- Inputs ----------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class _Fallback:
    value: Decimal
    note: str
    severity: Severity = Severity.WARNING


def _fallbacks(actual: FiscalYear, drivers: Mapping[DriverKey, Decimal]) -> dict[Input, _Fallback]:
    kpis = year_kpis(actual, None).values
    growth = drivers.get(DriverKey.REVENUE_GROWTH, ZERO)
    costs = -(
        actual.value(Line.COST_OF_SALES)
        + actual.value(Line.DISTRIBUTION_COSTS)
        + actual.value(Line.ADMINISTRATIVE_EXPENSES)
    )
    monthly_costs = max(costs, ZERO) / MONTHS

    def from_kpi(kpi: Kpi, default: Decimal, what: str) -> _Fallback:
        value = kpis.get(kpi)
        if value is None:
            return _Fallback(default, f"No driver or {actual.label} data: {what}")
        return _Fallback(value, f"No driver: {actual.label} value kept")

    return {
        Input.REVENUE_GROWTH: _Fallback(ZERO, "No driver: revenue held flat"),
        Input.GROSS_MARGIN: from_kpi(Kpi.GROSS_MARGIN, ONE, "no cost of sales assumed"),
        Input.OPEX_GROWTH: _Fallback(growth, "No driver: operating costs grow with revenue"),
        Input.INVESTMENT_TO_REVENUE: _Fallback(ZERO, "No driver: no investment"),
        Input.DA_TO_FIXED_ASSETS: _Fallback(ZERO, "No driver: no depreciation"),
        Input.DEBTOR_DAYS: from_kpi(Kpi.DEBTOR_DAYS, ZERO, "no receivables"),
        Input.CREDITOR_DAYS: from_kpi(Kpi.CREDITOR_DAYS, ZERO, "no payables"),
        Input.TAX_RATE: _Fallback(ZERO, "No driver: no tax"),
        Input.FINANCE_COSTS: _Fallback(
            abs(actual.value(Line.FINANCE_COSTS)), f"No driver: {actual.label} amount kept"
        ),
        Input.MINIMUM_CASH: _Fallback(
            (monthly_costs * DEFAULT_BUFFER_MONTHS).quantize(ONE),
            f"Policy: keep one month of {actual.label} operating costs as a cash buffer",
            Severity.INFO,
        ),
        Input.FUNDING_INTEREST_RATE: _Fallback(
            DEFAULT_FUNDING_RATE,
            "Policy: debt funding costs 10% a year until financing terms are set",
            Severity.INFO,
        ),
        Input.EQUITY_FUNDING_SHARE: _Fallback(
            DEFAULT_EQUITY_SHARE,
            "Policy: shortfalls are funded with new equity; set 0% to fund them with debt",
            Severity.INFO,
        ),
        Input.DEBT_REPAYMENT: _Fallback(
            actual.value(Line.BORROWINGS_CURRENT),
            f"Borrowings due within one year at {actual.label} end, repaid every year"
            if actual.value(Line.BORROWINGS_CURRENT)
            else f"No borrowings due within one year at {actual.label} end: none repaid",
            Severity.INFO,
        ),
    }


def check_input(key: Input, value: Decimal) -> None:
    spec = INPUT_SPECS[key]
    if not spec.minimum <= value <= spec.maximum:
        msg = f"{value} is outside {spec.minimum}..{spec.maximum} for {key.value}"
        raise ValueError(msg)


def target_ramp(
    start: Decimal, target: Target, last_actual_year: int, years: Sequence[int]
) -> list[Decimal]:
    """Values that climb evenly from ``start`` to ``target.value`` by ``target.year``, then hold.

    With a target year at or before the last actual year the target applies from the start.
    """
    steps = target.year - last_actual_year
    if steps <= 0:
        return [target.value for _ in years]
    out = []
    for year in years:
        done = min(max(year - last_actual_year, 0), steps)
        out.append((start + (target.value - start) * done / steps).quantize(RAMP_PRECISION))
    return out


def resolve_inputs(
    actual: FiscalYear,
    drivers: Mapping[DriverKey, Decimal],
    *,
    years: int = FORECAST_YEARS,
    overrides: Mapping[tuple[Input, str | None], Override] | None = None,
    h1_revenue_share: Decimal | None = None,
    targets: Mapping[DriverKey, Target] | None = None,
) -> tuple[ForecastInputs, list[Issue]]:
    """A value per year for every input: an override, else the driver, else a stated fallback.

    A driver with a management target climbs to it (``target_ramp``) instead of staying flat.
    An override keyed by ``(input, None)`` applies to every year; one keyed by a year label
    (``"FY2028"``) to that year only and wins over the all-years one.
    """
    ends = forecast_year_ends(actual.end, years)
    labels = tuple(fiscal_label(e) for e in ends)
    overrides = overrides or {}
    targets = targets or {}
    fallbacks = _fallbacks(actual, drivers)
    values: dict[Input, tuple[InputValue, ...]] = {}
    issues: list[Issue] = []
    for key in Input:
        driver_key = DRIVER_INPUTS.get(key)
        driver = None if driver_key is None else drivers.get(driver_key)
        target = None if driver_key is None else targets.get(driver_key)
        if driver is not None and driver_key is not None and target is not None:
            check_input(key, target.value)
            note = (
                f"Climbs from {format_value(driver_key, driver)} to the "
                f"{format_value(driver_key, target.value)} target by {target.label}"
            )
            ramp = target_ramp(driver, target, actual.end.year, [e.year for e in ends])
            base = [InputValue(v, InputOrigin.RAMP, note) for v in ramp]
        elif driver is not None:
            base = [InputValue(driver, InputOrigin.DRIVER)] * len(labels)
        else:
            fb = fallbacks[key]
            base = [InputValue(fb.value, InputOrigin.DEFAULT, fb.note)] * len(labels)
            issues.append(Issue(fb.severity, f"{key.value}: {fb.note}"))
        row = []
        for label, value in zip(labels, base, strict=True):
            ov = overrides.get((key, label)) or overrides.get((key, None))
            if ov is None:
                row.append(value)
                continue
            if not ov.reason.strip():
                msg = "An override needs a reason"
                raise ValueError(msg)
            check_input(key, ov.amount)
            row.append(InputValue(ov.amount, InputOrigin.OVERRIDE, ov.reason, ov))
        values[key] = tuple(row)
    unknown = {label for _, label in overrides if label is not None} - set(labels)
    if unknown:
        msg = f"Overrides for years outside the forecast: {', '.join(sorted(unknown))}"
        raise ValueError(msg)
    if h1_revenue_share is not None and not ZERO < h1_revenue_share < ONE:
        msg = f"H1 revenue share {h1_revenue_share} must be between 0 and 1"
        raise ValueError(msg)
    return ForecastInputs(labels, values, h1_revenue_share), issues


# --- Calendar --------------------------------------------------------------------------------


def add_months(end: date, months: int) -> date:
    """Month end ``months`` after the month of ``end`` (fiscal years end on a month end)."""
    index = end.year * 12 + end.month - 1 + months
    year, month = divmod(index, 12)
    return date(year, month + 1, calendar.monthrange(year, month + 1)[1])


def forecast_year_ends(last_actual: date, years: int) -> list[date]:
    return [add_months(last_actual, MONTHS * i) for i in range(1, years + 1)]


def month_ends(last_actual: date) -> list[date]:
    return [add_months(last_actual, i) for i in range(1, MONTHS + 1)]


def month_label(end: date) -> str:
    return f"{calendar.month_abbr[end.month]} {end.year}"


# --- Budget shape ----------------------------------------------------------------------------


def _ramp(growth: Decimal, months: int) -> list[Decimal]:
    """Weights that grow steadily through the year at the annual ``growth`` rate."""
    step = (ONE + growth) ** (ONE / MONTHS) if growth > -1 else ONE
    raw = [step**i for i in range(months)]
    total = sum(raw, ZERO)
    return [w / total for w in raw]


def monthly_weights(growth: Decimal, h1_share: Decimal | None = None) -> list[Decimal]:
    """How a year's flow is spread over its months: a growth ramp, or the H1/H2 split."""
    if h1_share is None:
        return _ramp(growth, MONTHS)
    half = MONTHS // 2
    within = _ramp(growth, half)
    return [h1_share * w for w in within] + [(ONE - h1_share) * w for w in within]


def allocate(total: Decimal, weights: Sequence[Decimal]) -> list[Decimal]:
    """Split ``total`` by ``weights``; the last part takes the remainder so the sum is exact."""
    parts = [total * w for w in weights[:-1]]
    return [*parts, total - sum(parts, ZERO)]


# --- One period ------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class _Flows:
    revenue: Decimal
    cost_of_sales: Decimal  # negative
    operating_costs: Decimal  # negative
    capex: Decimal  # positive spend
    capitalised_development: Decimal  # positive spend
    finance_costs: Decimal  # negative
    fraction: Decimal  # of a year
    revenue_window: Decimal  # trailing-twelve-month revenue before this period
    cost_window: Decimal  # trailing-twelve-month costs before this period (positive)


@dataclass(frozen=True, slots=True)
class _Rates:
    da: Decimal
    debtor_days: Decimal
    creditor_days: Decimal
    tax: Decimal
    minimum_cash: Decimal
    funding_rate: Decimal
    equity_share: Decimal
    debt_repayment: Decimal  # a year


def _rates(inputs: ForecastInputs, year: int) -> _Rates:
    return _Rates(
        da=inputs.at(Input.DA_TO_FIXED_ASSETS, year),
        debtor_days=inputs.at(Input.DEBTOR_DAYS, year),
        creditor_days=inputs.at(Input.CREDITOR_DAYS, year),
        tax=inputs.at(Input.TAX_RATE, year),
        minimum_cash=inputs.at(Input.MINIMUM_CASH, year),
        funding_rate=inputs.at(Input.FUNDING_INTEREST_RATE, year),
        equity_share=inputs.at(Input.EQUITY_FUNDING_SHARE, year),
        debt_repayment=inputs.at(Input.DEBT_REPAYMENT, year),
    )


def _step(opening: Mapping[FLine, Decimal], f: _Flows, r: _Rates) -> dict[FLine, Decimal]:
    v: dict[FLine, Decimal] = {line: opening.get(line, ZERO) for line in (*ASSETS, *LIABILITIES)}
    v.update({line: opening.get(line, ZERO) for line in EQUITY})

    # Fixed assets: depreciation on the opening balance, allocated pro rata.
    intangibles, ppe = v[FLine.INTANGIBLE_ASSETS], v[FLine.PROPERTY_PLANT_EQUIPMENT]
    fixed = intangibles + ppe
    da = r.da * f.fraction * fixed
    da_intangibles = da * intangibles / fixed if fixed else ZERO
    v[FLine.INTANGIBLE_ASSETS] = intangibles + f.capitalised_development - da_intangibles
    v[FLine.PROPERTY_PLANT_EQUIPMENT] = ppe + f.capex - (da - da_intangibles)

    # Income statement.
    gross = f.revenue + f.cost_of_sales
    ebitda = gross + f.operating_costs
    operating = ebitda - da
    funding_interest = -(r.funding_rate * f.fraction * v[FLine.FUNDING_FACILITY])
    pbt = operating + f.finance_costs + funding_interest
    tax = -(r.tax * pbt)
    net_income = pbt + tax
    v.update(
        {
            FLine.REVENUE: f.revenue,
            FLine.COST_OF_SALES: f.cost_of_sales,
            FLine.GROSS_PROFIT: gross,
            FLine.OPERATING_COSTS: f.operating_costs,
            FLine.EBITDA: ebitda,
            FLine.DEPRECIATION_AMORTISATION: -da,
            FLine.OTHER_OPERATING_ITEMS: ZERO,
            FLine.OPERATING_PROFIT: operating,
            FLine.FINANCE_COSTS: f.finance_costs,
            FLine.FUNDING_INTEREST: funding_interest,
            FLine.PROFIT_BEFORE_TAX: pbt,
            FLine.TAX: tax,
            FLine.NET_INCOME: net_income,
        }
    )

    # Working capital on trailing-twelve-month revenue and costs.
    costs = -(f.cost_of_sales + f.operating_costs) + da
    receivables = r.debtor_days / DAYS_IN_YEAR * (f.revenue_window + f.revenue)
    payables = r.creditor_days / DAYS_IN_YEAR * (f.cost_window + costs)
    change_receivables = -(receivables - v[FLine.TRADE_RECEIVABLES])
    change_payables = payables - v[FLine.TRADE_PAYABLES]
    v[FLine.TRADE_RECEIVABLES], v[FLine.TRADE_PAYABLES] = receivables, payables

    # Cash flow and funding.
    cfo = net_income + da + change_receivables + change_payables
    cfi = -(f.capex + f.capitalised_development)
    repaid = min(v[FLine.BORROWINGS], r.debt_repayment * f.fraction)
    v[FLine.BORROWINGS] -= repaid
    opening_cash = v[FLine.CASH]
    before_funding = opening_cash + cfo + cfi - repaid
    facility = v[FLine.FUNDING_FACILITY]
    if before_funding < r.minimum_cash:
        shortfall = r.minimum_cash - before_funding
        equity = r.equity_share * shortfall
        drawn = shortfall - equity
    else:
        equity = ZERO
        drawn = -min(facility, before_funding - r.minimum_cash)  # repay debt from the surplus
    financing = drawn + equity - repaid
    v[FLine.FUNDING_FACILITY] = facility + drawn
    v[FLine.NEW_EQUITY] += equity
    v[FLine.CASH] = before_funding + drawn + equity  # repayment is already out
    v[FLine.RETAINED_EARNINGS] += net_income
    v.update(
        {
            FLine.CF_NET_INCOME: net_income,
            FLine.CF_DEPRECIATION_AMORTISATION: da,
            FLine.CHANGE_IN_RECEIVABLES: change_receivables,
            FLine.CHANGE_IN_PAYABLES: change_payables,
            FLine.CASH_FROM_OPERATIONS: cfo,
            FLine.CAPEX: -f.capex,
            FLine.CAPITALISED_DEVELOPMENT: -f.capitalised_development,
            FLine.CASH_FROM_INVESTING: cfi,
            FLine.REPAYMENT_BORROWINGS: -repaid,
            FLine.FUNDING_DRAWN: drawn,
            FLine.EQUITY_RAISED: equity,
            FLine.CASH_FROM_FINANCING: financing,
            FLine.NET_CHANGE_IN_CASH: cfo + cfi + financing,
            FLine.OPENING_CASH: opening_cash,
            FLine.CLOSING_CASH: opening_cash + cfo + cfi + financing,
            FLine.FREE_CASH_FLOW: cfo + cfi,
            FLine.CASH_BEFORE_FUNDING: before_funding,
        }
    )
    _totals(v)
    return v


def _totals(v: dict[FLine, Decimal]) -> None:
    v[FLine.TOTAL_ASSETS] = sum((v.get(line, ZERO) for line in ASSETS), ZERO)
    v[FLine.TOTAL_LIABILITIES] = sum((v.get(line, ZERO) for line in LIABILITIES), ZERO)
    v[FLine.TOTAL_EQUITY] = sum((v.get(line, ZERO) for line in EQUITY), ZERO)


# --- The last actual year on forecast lines ---------------------------------------------------


def actual_period(year: FiscalYear) -> ForecastPeriod:
    """The last historical year mapped to the forecast's lines (the opening position)."""
    g = year.value
    if year.get(Line.REVENUE) is None:
        msg = f"{year.label} has no revenue to forecast from"
        raise ForecastError(msg)
    if year.get(Line.CASH) is None or year.get(Line.TOTAL_ASSETS) is None:
        msg = f"{year.label} has no balance sheet to start the forecast from"
        raise ForecastError(msg)
    da = g(Line.DEPRECIATION_AMORTISATION)
    revenue, cost_of_sales = g(Line.REVENUE), g(Line.COST_OF_SALES)
    operating_costs = g(Line.DISTRIBUTION_COSTS) + g(Line.ADMINISTRATIVE_EXPENSES) + da
    ebitda = revenue + cost_of_sales + operating_costs
    other_items = (
        g(Line.OTHER_OPERATING_INCOME) + g(Line.EXCEPTIONAL_ITEMS) + g(Line.OTHER_OPERATING_ITEMS)
    )
    finance = g(Line.FINANCE_INCOME) + g(Line.FINANCE_COSTS) + g(Line.OTHER_FINANCE_ITEMS)
    operating = ebitda - da + other_items
    pbt = operating + finance
    v: dict[FLine, Decimal] = {
        FLine.REVENUE: revenue,
        FLine.COST_OF_SALES: cost_of_sales,
        FLine.GROSS_PROFIT: revenue + cost_of_sales,
        FLine.OPERATING_COSTS: operating_costs,
        FLine.EBITDA: ebitda,
        FLine.DEPRECIATION_AMORTISATION: -da,
        FLine.OTHER_OPERATING_ITEMS: other_items,
        FLine.OPERATING_PROFIT: operating,
        FLine.FINANCE_COSTS: finance,
        FLine.FUNDING_INTEREST: ZERO,
        FLine.PROFIT_BEFORE_TAX: pbt,
        FLine.TAX: g(Line.TAX),
        FLine.NET_INCOME: pbt + g(Line.TAX),
        FLine.INTANGIBLE_ASSETS: g(Line.INTANGIBLE_ASSETS),
        FLine.PROPERTY_PLANT_EQUIPMENT: g(Line.PROPERTY_PLANT_EQUIPMENT),
        FLine.INVESTMENTS: g(Line.INVESTMENTS),
        FLine.INVENTORIES: g(Line.INVENTORIES),
        FLine.TRADE_RECEIVABLES: g(Line.TRADE_RECEIVABLES),
        FLine.OTHER_RECEIVABLES: g(Line.OTHER_RECEIVABLES),
        FLine.OTHER_ASSETS: g(Line.OTHER_ASSETS),
        FLine.CASH: g(Line.CASH),
        FLine.TRADE_PAYABLES: g(Line.TRADE_PAYABLES),
        FLine.OTHER_PAYABLES: g(Line.OTHER_PAYABLES),
        FLine.BORROWINGS: g(Line.BORROWINGS_CURRENT) + g(Line.BORROWINGS_NON_CURRENT),
        FLine.LEASE_LIABILITIES: g(Line.LEASE_LIABILITIES),
        FLine.DEFERRED_INCOME: g(Line.DEFERRED_INCOME),
        FLine.DEFERRED_CONSIDERATION: g(Line.DEFERRED_CONSIDERATION),
        FLine.OTHER_LIABILITIES: g(Line.OTHER_LIABILITIES),
        FLine.FUNDING_FACILITY: ZERO,
        FLine.NEW_EQUITY: ZERO,
        FLine.SHARE_CAPITAL: g(Line.SHARE_CAPITAL),
        FLine.SHARE_PREMIUM: g(Line.SHARE_PREMIUM),
        FLine.RETAINED_EARNINGS: g(Line.RETAINED_EARNINGS),
        FLine.OTHER_RESERVES: g(Line.OTHER_RESERVES) + g(Line.OTHER_EQUITY),
    }
    cash_flow = {
        FLine.CASH_FROM_OPERATIONS: Line.CASH_FROM_OPERATIONS,
        FLine.CAPEX: Line.CAPEX,
        FLine.CAPITALISED_DEVELOPMENT: Line.CAPITALISED_DEVELOPMENT,
        FLine.CASH_FROM_INVESTING: Line.CASH_FROM_INVESTING,
        FLine.REPAYMENT_BORROWINGS: Line.REPAYMENT_BORROWINGS,
        FLine.CASH_FROM_FINANCING: Line.CASH_FROM_FINANCING,
        FLine.NET_CHANGE_IN_CASH: Line.NET_CHANGE_IN_CASH,
        FLine.OPENING_CASH: Line.OPENING_CASH,
        FLine.CLOSING_CASH: Line.CLOSING_CASH,
    }
    v.update({fl: amount for fl, hl in cash_flow.items() if (amount := year.get(hl)) is not None})
    if FLine.CASH_FROM_OPERATIONS in v and FLine.CASH_FROM_INVESTING in v:
        v[FLine.FREE_CASH_FLOW] = v[FLine.CASH_FROM_OPERATIONS] + v[FLine.CASH_FROM_INVESTING]
    _totals(v)
    start = add_months(year.end, -MONTHS) + timedelta(days=1)
    return ForecastPeriod(year.label, start, year.end, v)


# --- Build -----------------------------------------------------------------------------------


def _investment_mix(actual: ForecastPeriod) -> Decimal:
    """Share of investment that goes to intangible assets.

    The cash flow split is used when both lines were reported; otherwise the balance sheet mix
    of fixed assets, since a single "capex" line often includes intangible purchases.
    """
    capex, development = -actual[FLine.CAPEX], -actual[FLine.CAPITALISED_DEVELOPMENT]
    if capex > 0 and development > 0:
        return development / (capex + development)
    fixed = actual[FLine.INTANGIBLE_ASSETS] + actual[FLine.PROPERTY_PLANT_EQUIPMENT]
    return actual[FLine.INTANGIBLE_ASSETS] / fixed if fixed else ZERO


def _annual_flows(
    inputs: ForecastInputs, year: int, revenue_before: Decimal, opex_before: Decimal, mix: Decimal
) -> _Flows:
    revenue = revenue_before * (ONE + inputs.at(Input.REVENUE_GROWTH, year))
    investment = inputs.at(Input.INVESTMENT_TO_REVENUE, year) * revenue
    return _Flows(
        revenue=revenue,
        cost_of_sales=-(ONE - inputs.at(Input.GROSS_MARGIN, year)) * revenue,
        operating_costs=opex_before * (ONE + inputs.at(Input.OPEX_GROWTH, year)),
        capex=investment * (ONE - mix),
        capitalised_development=investment * mix,
        finance_costs=-inputs.at(Input.FINANCE_COSTS, year),
        fraction=ONE,
        revenue_window=ZERO,
        cost_window=ZERO,
    )


def _budget(
    actual: ForecastPeriod, inputs: ForecastInputs, year_flows: _Flows
) -> list[ForecastPeriod]:
    """The first forecast year month by month, adding up exactly to the year's flows."""
    revenue_weights = monthly_weights(inputs.at(Input.REVENUE_GROWTH, 0), inputs.h1_revenue_share)
    cost_weights = monthly_weights(inputs.at(Input.OPEX_GROWTH, 0))
    revenue = allocate(year_flows.revenue, revenue_weights)
    cost_of_sales = allocate(year_flows.cost_of_sales, revenue_weights)
    capex = allocate(year_flows.capex, revenue_weights)
    development = allocate(year_flows.capitalised_development, revenue_weights)
    opex = allocate(year_flows.operating_costs, cost_weights)
    finance = allocate(year_flows.finance_costs, [ONE / MONTHS] * MONTHS)
    rates = _rates(inputs, 0)
    prior_revenue = actual[FLine.REVENUE]
    prior_costs = -(actual[FLine.COST_OF_SALES] + actual[FLine.OPERATING_COSTS])
    prior_costs -= actual[FLine.DEPRECIATION_AMORTISATION]

    months: list[ForecastPeriod] = []
    position: Mapping[FLine, Decimal] = actual.values
    start = actual.end + timedelta(days=1)
    revenue_so_far = costs_so_far = ZERO
    for m, end in enumerate(month_ends(actual.end)):
        left = Decimal(MONTHS - 1 - m) / MONTHS  # share of the prior year still in the window
        flows = _Flows(
            revenue=revenue[m],
            cost_of_sales=cost_of_sales[m],
            operating_costs=opex[m],
            capex=capex[m],
            capitalised_development=development[m],
            finance_costs=finance[m],
            fraction=ONE / MONTHS,
            revenue_window=revenue_so_far + left * prior_revenue,
            cost_window=costs_so_far + left * prior_costs,
        )
        values = _step(position, flows, rates)
        revenue_so_far += values[FLine.REVENUE]
        costs_so_far += -(values[FLine.COST_OF_SALES] + values[FLine.OPERATING_COSTS])
        costs_so_far -= values[FLine.DEPRECIATION_AMORTISATION]
        months.append(ForecastPeriod(month_label(end), start, end, values))
        position, start = values, end + timedelta(days=1)
    return months


def _aggregate(label: str, months: Sequence[ForecastPeriod]) -> ForecastPeriod:
    first, last = months[0], months[-1]
    values: dict[FLine, Decimal] = {}
    for line in FLine:
        if line in _OPENING_ONLY:
            values[line] = first[line]
        elif line in BALANCES:
            values[line] = last[line]
        else:
            values[line] = sum((m[line] for m in months), ZERO)
    # Cash before funding for the year: what cash would be had nothing been drawn all year.
    values[FLine.CASH_BEFORE_FUNDING] = (
        last[FLine.CASH] - values[FLine.FUNDING_DRAWN] - values[FLine.EQUITY_RAISED]
    )
    return ForecastPeriod(label, first.start, last.end, values)


def _trade_terms_opening(
    actual: ForecastPeriod, inputs: ForecastInputs
) -> tuple[ForecastPeriod, list[Issue]]:
    """Move the part of trade balances beyond normal terms to "other", where it stays flat.

    A trade balance of more than ``PLAUSIBLE_DAYS`` of activity usually holds other items
    (accruals, deferred consideration, grants). Scaling it with revenue or costs would invent
    cash; dropping it to the driver's days would pay it out in the first month. The trade part
    at the first year's days moves with activity; the rest is kept as it is.
    """
    revenue = actual[FLine.REVENUE]
    costs = (
        -(actual[FLine.COST_OF_SALES] + actual[FLine.OPERATING_COSTS])
        - actual[FLine.DEPRECIATION_AMORTISATION]
    )
    moves = (
        (FLine.TRADE_RECEIVABLES, FLine.OTHER_RECEIVABLES, revenue, Input.DEBTOR_DAYS),
        (FLine.TRADE_PAYABLES, FLine.OTHER_PAYABLES, costs, Input.CREDITOR_DAYS),
    )
    values = dict(actual.values)
    issues: list[Issue] = []
    for trade, other, activity, days_input in moves:
        balance = values.get(trade, ZERO)
        if activity <= 0 or balance <= 0:
            continue
        days = balance / activity * DAYS_IN_YEAR
        terms = inputs.at(days_input, 0)
        if days <= PLAUSIBLE_DAYS or days <= terms:
            continue
        kept = (terms / DAYS_IN_YEAR * activity).quantize(ONE)
        values[trade], values[other] = kept, values.get(other, ZERO) + balance - kept
        issues.append(
            Issue(
                Severity.INFO,
                f"{actual.label} {trade} of {show(balance)} is {days:.0f} days, beyond trade "
                f"terms: {show(balance - kept)} kept flat as {other}, {show(kept)} moves with "
                "activity",
            )
        )
    if not issues:
        return actual, issues
    return ForecastPeriod(actual.label, actual.start, actual.end, values), issues


def build_forecast(
    actual_year: FiscalYear, inputs: ForecastInputs, *, tolerance: Decimal = TOLERANCE
) -> Forecast:
    """An integrated forecast for ``inputs.years`` from the closing position of ``actual_year``."""
    actual, opening_issues = _trade_terms_opening(actual_period(actual_year), inputs)
    mix = _investment_mix(actual)
    ends = forecast_year_ends(actual.end, len(inputs.years))

    first = _annual_flows(inputs, 0, actual[FLine.REVENUE], actual[FLine.OPERATING_COSTS], mix)
    months = _budget(actual, inputs, first)
    years = [_aggregate(inputs.years[0], months)]
    for i in range(1, len(inputs.years)):
        prior = years[-1]
        flows = _annual_flows(inputs, i, prior[FLine.REVENUE], prior[FLine.OPERATING_COSTS], mix)
        values = _step(prior.values, flows, _rates(inputs, i))
        years.append(
            ForecastPeriod(inputs.years[i], prior.end + timedelta(days=1), ends[i], values)
        )

    checks = _checks(actual, years, months, tolerance)
    deferred = actual[FLine.DEFERRED_CONSIDERATION]
    if deferred:
        opening_issues.append(
            Issue(
                Severity.WARNING,
                f"Deferred acquisition consideration of {show(deferred)} is held on the balance "
                "sheet and never paid in cash: right if it is settled in shares; if it is paid "
                "in cash, add the payments to the funding need",
            )
        )
    issues = [
        *opening_issues,
        *(
            Issue(Severity.ERROR, f"{c.name} fails by {c.difference:,.2f}: {c.detail}")
            for c in checks
            if not c.passed
        ),
    ]
    funding = funding_summary(months, years[1:], actual[FLine.CASH])
    if funding.first_funding_period is not None:
        out = (
            f"; it would run out in {funding.cash_out_period}"
            if funding.cash_out_period and funding.cash_out_period != funding.first_funding_period
            else ""
        )
        split = (
            f" ({funding.equity_raised:,.0f} as new equity)"
            if funding.equity_raised > TOLERANCE
            else ""
        )
        issues.append(
            Issue(
                Severity.WARNING,
                f"Cash falls below the minimum in {funding.first_funding_period}{out}: the plan "
                f"needs up to {funding.peak_funding:,.0f} of funding{split}",
            )
        )
    return Forecast(
        actual, tuple(years), tuple(months), inputs, funding, tuple(checks), tuple(issues)
    )


# --- Checks and funding ----------------------------------------------------------------------


def _check(name: str, diff: Decimal, detail: str, tolerance: Decimal) -> CheckResult:
    return CheckResult(name, abs(diff) <= tolerance, diff, detail)


def _period_checks(p: ForecastPeriod, opening_cash: Decimal, tol: Decimal) -> list[CheckResult]:
    balance = p[FLine.TOTAL_ASSETS] - p[FLine.TOTAL_LIABILITIES] - p[FLine.TOTAL_EQUITY]
    reconcile = opening_cash + p[FLine.NET_CHANGE_IN_CASH] - p[FLine.CLOSING_CASH]
    return [
        _check(
            "balance_sheet_balances", balance, f"{p.label}: assets - (liabilities + equity)", tol
        ),
        _check("cash_reconciles", reconcile, f"{p.label}: opening + net flow - closing", tol),
        _check(
            "cash_matches_balance_sheet",
            p[FLine.CLOSING_CASH] - p[FLine.CASH],
            f"{p.label}: cash flow closing cash - balance sheet cash",
            tol,
        ),
    ]


def _checks(
    actual: ForecastPeriod,
    years: Sequence[ForecastPeriod],
    months: Sequence[ForecastPeriod],
    tol: Decimal,
) -> list[CheckResult]:
    opening = (
        actual[FLine.TOTAL_ASSETS] - actual[FLine.TOTAL_LIABILITIES] - actual[FLine.TOTAL_EQUITY]
    )
    checks = [_check("opening_balance_sheet_balances", opening, f"{actual.label} closing", tol)]
    cash = actual[FLine.CASH]
    for p in years:
        checks += _period_checks(p, cash, tol)
        cash = p[FLine.CASH]
    cash = actual[FLine.CASH]
    month_checks = []
    for p in months:
        month_checks += _period_checks(p, cash, tol)
        cash = p[FLine.CASH]
    failed = [c for c in month_checks if not c.passed]
    checks.append(
        CheckResult(
            "budget_months_tie",
            not failed,
            Decimal(len(failed)),
            f"{len(month_checks) - len(failed)}/{len(month_checks)} monthly checks pass"
            + (f"; first failure: {failed[0].detail}" if failed else ""),
        )
    )
    if months:
        year = years[0]
        for line in (FLine.REVENUE, FLine.NET_INCOME, FLine.NET_CHANGE_IN_CASH):
            total = sum((m[line] for m in months), ZERO)
            checks.append(
                _check(
                    "budget_adds_up_to_first_year",
                    total - year[line],
                    f"{year.label} {line.value}: sum of months - year",
                    tol,
                )
            )
    return checks


def funding_summary(
    months: Sequence[ForecastPeriod],
    later_years: Sequence[ForecastPeriod],
    opening_cash: Decimal,
) -> FundingSummary:
    """Runway and funding need over the budget months and the annual years after them.

    Funding (debt and new equity) is sized to keep the minimum cash; the runway is how long the
    cash would last without it: months until the unfunded balance reaches zero, at an even burn
    within the period that crosses (monthly in the budget year, yearly after it).
    """
    periods = [*months, *later_years]

    def outstanding(p: ForecastPeriod) -> Decimal:
        return p[FLine.FUNDING_FACILITY] + p[FLine.NEW_EQUITY]

    unfunded = [p[FLine.CASH] - outstanding(p) for p in periods]
    low = min(range(len(periods)), key=unfunded.__getitem__)
    peak = max(periods, key=outstanding)
    first = next(
        (
            i
            for i, p in enumerate(periods)
            if p[FLine.FUNDING_DRAWN] > 0 or p[FLine.EQUITY_RAISED] > 0
        ),
        None,
    )
    runway: Decimal | None = None
    out = next((i for i, cash in enumerate(unfunded) if cash < 0), None)
    if out is not None:
        start = unfunded[out - 1] if out else opening_cash
        share = max(ZERO, min(ONE, start / (start - unfunded[out]))) if start > 0 else ZERO
        if out < len(months):
            runway = Decimal(out) + share
        else:
            runway = Decimal(MONTHS * (out - len(months) + 1)) + MONTHS * share
    return FundingSummary(
        lowest_unfunded_cash=unfunded[low],
        lowest_unfunded_cash_period=periods[low].label,
        peak_funding=outstanding(peak),
        peak_funding_period=peak.label if outstanding(peak) > 0 else None,
        first_funding_period=periods[first].label if first is not None else None,
        runway_months=runway,
        cash_out_period=periods[out].label if out is not None else None,
        equity_raised=periods[-1][FLine.NEW_EQUITY],
        peak_debt=max(p[FLine.FUNDING_FACILITY] for p in periods),
    )


def lines_of(statement: Statement) -> Iterable[FLine]:
    return (line for line in FLine if STATEMENT_OF[line] is statement)
