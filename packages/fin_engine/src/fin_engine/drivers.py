"""Forecast drivers: the inputs the forecast runs on, each traced to where it came from.

Baseline drivers are computed here from the historical statements, so every one of them cites
the documents behind the lines it was computed from. Later layers may replace a value with one
taken from a document (guidance, targets) or typed by a person; the baseline is kept for
comparison and the change is recorded with its reason.

Ratios are fractions (``0.25`` is 25 %).
"""

from collections.abc import Sequence
from dataclasses import dataclass, replace
from decimal import Decimal
from enum import StrEnum

from fin_engine.historicals import FiscalYear, Historicals, Line, Override
from fin_engine.kpis import KPI_INPUTS, Kpi, YearKpis

# A ratio that moved by more than this between the last two years is flagged for review.
VOLATILITY_THRESHOLD = Decimal("0.5")
# Investment above this share of revenue, or one that jumped between years, is treated as a
# one-off (an acquisition, a platform build): repeating it every year would invent a business.
INVESTMENT_OUTLIER = Decimal(1)
# Working-capital days outside this range are rarely trade terms: the balance usually holds
# other items (accruals, deferred consideration, grants), so it is not scaled with activity.
PLAUSIBLE_DAYS = Decimal(120)
POLICY_DAYS = Decimal(60)


class DriverKey(StrEnum):
    REVENUE_GROWTH = "revenue_growth"
    CUSTOMER_COUNT = "customer_count"
    REVENUE_PER_CUSTOMER = "revenue_per_customer"
    GROSS_MARGIN = "gross_margin"
    OPEX_GROWTH = "opex_growth"
    HEADCOUNT = "headcount"
    COST_PER_HEAD = "cost_per_head"
    INVESTMENT_TO_REVENUE = "investment_to_revenue"
    DA_TO_FIXED_ASSETS = "da_to_fixed_assets"
    DEBTOR_DAYS = "debtor_days"
    CREDITOR_DAYS = "creditor_days"
    TAX_RATE = "tax_rate"
    FINANCE_COSTS = "finance_costs"


class Unit(StrEnum):
    RATIO = "ratio"
    DAYS = "days"
    AMOUNT = "amount"  # in the reporting currency
    COUNT = "count"


class Method(StrEnum):
    HISTORICAL = "historical"  # computed from the historical statements
    DOCUMENT = "document"  # the value is printed in the cited documents (guidance, targets)
    JUDGEMENT = "judgement"  # proposed by a model from cited context; the number is not printed
    OVERRIDE = "override"  # typed by a person


@dataclass(frozen=True, slots=True)
class DriverSpec:
    unit: Unit
    description: str
    minimum: Decimal
    maximum: Decimal


DRIVER_SPECS: dict[DriverKey, DriverSpec] = {
    DriverKey.REVENUE_GROWTH: DriverSpec(
        Unit.RATIO, "Annual revenue growth", Decimal("-0.9"), Decimal(5)
    ),
    DriverKey.CUSTOMER_COUNT: DriverSpec(
        Unit.COUNT, "Customers at year end", Decimal(0), Decimal(10**9)
    ),
    DriverKey.REVENUE_PER_CUSTOMER: DriverSpec(
        Unit.AMOUNT, "Revenue per customer", Decimal(0), Decimal(10**12)
    ),
    DriverKey.GROSS_MARGIN: DriverSpec(
        Unit.RATIO, "Gross profit / revenue", Decimal(-1), Decimal(1)
    ),
    DriverKey.OPEX_GROWTH: DriverSpec(
        Unit.RATIO,
        "Annual growth of distribution and administrative costs",
        Decimal("-0.9"),
        Decimal(5),
    ),
    DriverKey.HEADCOUNT: DriverSpec(Unit.COUNT, "Employees", Decimal(0), Decimal(10**7)),
    DriverKey.COST_PER_HEAD: DriverSpec(
        Unit.AMOUNT, "Operating costs per employee", Decimal(0), Decimal(10**9)
    ),
    DriverKey.INVESTMENT_TO_REVENUE: DriverSpec(
        Unit.RATIO,
        "Capex and capitalised development / revenue",
        Decimal(0),
        Decimal(10),
    ),
    DriverKey.DA_TO_FIXED_ASSETS: DriverSpec(
        Unit.RATIO,
        "Depreciation and amortisation / closing fixed assets",
        Decimal(0),
        Decimal(1),
    ),
    DriverKey.DEBTOR_DAYS: DriverSpec(
        Unit.DAYS, "Trade receivables in days of revenue", Decimal(0), Decimal(730)
    ),
    DriverKey.CREDITOR_DAYS: DriverSpec(
        Unit.DAYS, "Trade payables in days of costs", Decimal(0), Decimal(730)
    ),
    DriverKey.TAX_RATE: DriverSpec(
        Unit.RATIO,
        "Tax charge / profit before tax (a credit on losses is a positive rate)",
        Decimal(-1),
        Decimal(1),
    ),
    DriverKey.FINANCE_COSTS: DriverSpec(
        Unit.AMOUNT, "Annual finance costs", Decimal(0), Decimal(10**12)
    ),
}


@dataclass(frozen=True, slots=True)
class Target:
    """A value management aims to reach by a fiscal year (e.g. revenue CAGR of 50% to FY2030).

    It does not replace the driver: the base case climbs from the driver's value to the target
    by ``year``, the upside case runs at the target and the downside case at the driver's value.
    The number must be printed in the cited documents.
    """

    value: Decimal
    year: int  # last fiscal year of the target, e.g. 2030 for FY2030
    rationale: str
    sources: tuple[str, ...]

    @property
    def label(self) -> str:
        return f"FY{self.year}"


@dataclass(frozen=True, slots=True)
class Driver:
    key: DriverKey
    value: Decimal
    method: Method
    rationale: str
    sources: tuple[str, ...]  # opaque ids the caller resolves to citations
    basis: tuple[str, ...] = ()  # fiscal years the value was computed from
    baseline: Decimal | None = None  # historical value, kept when a later layer changes it
    warnings: tuple[str, ...] = ()
    override: Override | None = None
    target: Target | None = None

    @property
    def unit(self) -> Unit:
        return DRIVER_SPECS[self.key].unit

    def in_bounds(self, value: Decimal) -> bool:
        spec = DRIVER_SPECS[self.key]
        return spec.minimum <= value <= spec.maximum


# Driver → KPI it is read from (operating counts are read straight from the statements).
_FROM_KPI: dict[DriverKey, Kpi] = {
    DriverKey.REVENUE_GROWTH: Kpi.REVENUE_GROWTH,
    DriverKey.REVENUE_PER_CUSTOMER: Kpi.REVENUE_PER_CUSTOMER,
    DriverKey.GROSS_MARGIN: Kpi.GROSS_MARGIN,
    DriverKey.OPEX_GROWTH: Kpi.OPEX_GROWTH,
    DriverKey.COST_PER_HEAD: Kpi.COST_PER_HEAD,
    DriverKey.INVESTMENT_TO_REVENUE: Kpi.INVESTMENT_TO_REVENUE,
    DriverKey.DA_TO_FIXED_ASSETS: Kpi.DA_TO_FIXED_ASSETS,
    DriverKey.DEBTOR_DAYS: Kpi.DEBTOR_DAYS,
    DriverKey.CREDITOR_DAYS: Kpi.CREDITOR_DAYS,
    DriverKey.TAX_RATE: Kpi.EFFECTIVE_TAX_RATE,
}
_FROM_LINE: dict[DriverKey, Line] = {
    DriverKey.CUSTOMER_COUNT: Line.CUSTOMER_COUNT,
    DriverKey.HEADCOUNT: Line.HEADCOUNT,
    DriverKey.FINANCE_COSTS: Line.FINANCE_COSTS,
}
# Growth rates compare with the prior year, so they cite both years.
_TWO_YEAR = frozenset({DriverKey.REVENUE_GROWTH, DriverKey.OPEX_GROWTH})


def _sources(years: Sequence[FiscalYear], lines: Sequence[Line]) -> tuple[str, ...]:
    seen: dict[str, None] = {}
    for year in years:
        for line in lines:
            value = year.lines.get(line)
            if value is not None:
                seen.update(dict.fromkeys(value.sources))
    return tuple(seen)


def format_value(key: DriverKey, value: Decimal) -> str:
    unit = DRIVER_SPECS[key].unit
    if unit is Unit.RATIO:
        return f"{value * 100:.1f}%"
    if unit is Unit.DAYS:
        return f"{value:.0f} days"
    return f"{value:,.0f}"


def baseline_drivers(historicals: Historicals, kpis: Sequence[YearKpis]) -> list[Driver]:
    """One driver per key the history supports, from the latest year that has it."""
    years = historicals.years
    drivers: list[Driver] = []
    for key in DriverKey:
        found = _latest(key, years, kpis)
        if found is None:
            continue
        index, value = found
        year = years[index]
        prior = years[index - 1] if index else None
        cited_years = [prior, year] if key in _TWO_YEAR and prior else [year]
        lines = KPI_INPUTS[_FROM_KPI[key]] if key in _FROM_KPI else (_FROM_LINE[key],)
        warnings: list[str] = []
        prior_value = _value_at(key, index - 1, years, kpis) if index else None
        rationale = f"{DRIVER_SPECS[key].description} in {year.label}: {format_value(key, value)}"
        if prior_value is not None and prior:
            rationale += f" ({prior.label}: {format_value(key, prior_value)})"
            if _volatile(value, prior_value):
                warnings.append(
                    f"Moved from {format_value(key, prior_value)} to "
                    f"{format_value(key, value)} in one year; "
                    "check whether the latest year is representative"
                )
        driver = Driver(
            key=key,
            value=value,
            method=Method.HISTORICAL,
            rationale=rationale,
            sources=_sources([y for y in cited_years if y], lines),
            basis=tuple(y.label for y in cited_years if y),
            warnings=tuple(warnings),
        )
        drivers.append(_sanity(driver, year, prior, prior_value))
    return drivers


def _sanity(
    driver: Driver, year: FiscalYear, prior: FiscalYear | None, prior_value: Decimal | None
) -> Driver:
    """Replace a historical value that cannot be a recurring rate; the raw value stays visible.

    The result is still ``historical`` (computed from the statements) but carries the raw value
    as its baseline and a warning, so the reviewer sees both and can override either way.
    """
    key, raw = driver.key, driver.value
    if key is DriverKey.INVESTMENT_TO_REVENUE:
        one_off = raw > INVESTMENT_OUTLIER or (
            prior_value is not None and _volatile(raw, prior_value) and raw > prior_value
        )
        revenue = year.get(Line.REVENUE)
        da = year.get(Line.DEPRECIATION_AMORTISATION)
        if not one_off or not revenue or da is None:
            return driver
        value = abs(da) / revenue
        why = (
            f"{year.label} investment of {format_value(key, raw)} of revenue looks one-off"
            + (
                f" ({prior.label}: {format_value(key, prior_value)})"
                if prior and prior_value
                else ""
            )
            + f"; held at the depreciation and amortisation level ({format_value(key, value)}), "
            "which keeps the asset base"
        )
        lines: tuple[Line, ...] = (Line.DEPRECIATION_AMORTISATION, Line.REVENUE)
    elif key in {DriverKey.DEBTOR_DAYS, DriverKey.CREDITOR_DAYS}:
        if raw <= PLAUSIBLE_DAYS:
            return driver
        usable_prior = prior_value is not None and prior_value <= PLAUSIBLE_DAYS
        value = prior_value if usable_prior and prior_value is not None else POLICY_DAYS
        source = f"{prior.label} value" if usable_prior and prior else "60 days, a common term"
        why = (
            f"{format_value(key, raw)} in {year.label} is beyond normal trade terms (the balance "
            "likely "
            f"includes other items); {source} used instead"
        )
        lines = ()
    else:
        return driver
    return replace(
        driver,
        value=value,
        rationale=why,
        sources=tuple(dict.fromkeys((*driver.sources, *_sources([year], lines)))),
        baseline=raw,
        warnings=(*driver.warnings, f"{why}; review"),
    )


def _value_at(
    key: DriverKey, index: int, years: Sequence[FiscalYear], kpis: Sequence[YearKpis]
) -> Decimal | None:
    if key in _FROM_KPI:
        return kpis[index].values.get(_FROM_KPI[key])
    value = years[index].get(_FROM_LINE[key])
    return None if value is None else abs(value)


def _latest(
    key: DriverKey, years: Sequence[FiscalYear], kpis: Sequence[YearKpis]
) -> tuple[int, Decimal] | None:
    for index in range(len(years) - 1, -1, -1):
        value = _value_at(key, index, years, kpis)
        if value is not None:
            return index, value
    return None


def _volatile(now: Decimal, before: Decimal) -> bool:
    scale = max(abs(now), abs(before))
    return scale > 0 and abs(now - before) / scale > VOLATILITY_THRESHOLD


def apply_document_value(
    driver: Driver,
    value: Decimal,
    rationale: str,
    sources: Sequence[str],
    *,
    method: Method = Method.DOCUMENT,
) -> Driver:
    """Replace a value with one backed by cited documents; the baseline is kept.

    ``Method.JUDGEMENT`` marks a value reasoned from the sources (e.g. "the latest year includes
    a one-off") whose number does not itself appear in them, so a person knows to check it.
    """
    if method not in {Method.DOCUMENT, Method.JUDGEMENT}:
        msg = f"{method} is not a document-backed method"
        raise ValueError(msg)
    if not sources:
        msg = "A document-based driver must cite at least one source"
        raise ValueError(msg)
    if not driver.in_bounds(value):
        msg = f"{value} is outside the allowed range for {driver.key}"
        raise ValueError(msg)
    return replace(
        driver,
        value=value,
        method=method,
        rationale=rationale,
        sources=tuple(dict.fromkeys(sources)),
        baseline=driver.baseline if driver.baseline is not None else driver.value,
    )


def apply_target(driver: Driver, target: Target) -> Driver:
    """Attach a cited management target; the driver's own value is unchanged."""
    if not target.sources:
        msg = "A target must cite at least one source"
        raise ValueError(msg)
    if not driver.in_bounds(target.value):
        msg = f"{target.value} is outside the allowed range for {driver.key}"
        raise ValueError(msg)
    return replace(driver, target=target)


def apply_override(driver: Driver, override: Override) -> Driver:
    """A person's value wins; the reason and author are kept as the driver's source."""
    if not override.reason.strip():
        msg = "An override needs a reason"
        raise ValueError(msg)
    if not driver.in_bounds(override.amount):
        msg = f"{override.amount} is outside the allowed range for {driver.key}"
        raise ValueError(msg)
    return replace(
        driver,
        value=override.amount,
        method=Method.OVERRIDE,
        baseline=driver.baseline if driver.baseline is not None else driver.value,
        override=override,
    )
