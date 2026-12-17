"""Scenarios: the base forecast and upside and downside cases built from the same engine.

A scenario does not have its own model. It is the base case's inputs (approved drivers, the
base overrides and policies) with stated adjustments on top, and the same forecast engine runs
on them, so every scenario ties exactly like the base case and differences come only from
inputs a person can see.

Each input of a scenario is, in order of precedence:

1. a person's override for that scenario (one year, else all years);
2. the base value moved by the scenario's default adjustment, kept within the input's range;
3. the base value.

The default adjustments are a stated, symmetric sensitivity on the drivers that move cash the
most for an early-stage company (growth, margin, cost growth, collection). They are policies
shown next to each value, not forecasts; a reviewer replaces them with company-specific views.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum
from itertools import pairwise

from fin_engine.drivers import DRIVER_SPECS, DriverKey, Target, format_value
from fin_engine.forecast import (
    DRIVER_INPUTS,
    INPUT_SPECS,
    FLine,
    Forecast,
    ForecastInputs,
    Input,
    InputOrigin,
    InputValue,
    check_input,
)
from fin_engine.historicals import Override
from fin_engine.money import TOLERANCE

ZERO = Decimal(0)


class ScenarioName(StrEnum):
    BASE = "base"
    UPSIDE = "upside"
    DOWNSIDE = "downside"


@dataclass(frozen=True, slots=True)
class Adjustment:
    """A change to one input in every forecast year.

    ``delta`` is added to the base value; with ``level`` set the input takes that value instead
    (a management target, or the driver without its climb to the target).
    """

    input: Input
    delta: Decimal
    note: str
    level: Decimal | None = None


D = Decimal
DEFAULT_ADJUSTMENTS: Mapping[ScenarioName, tuple[Adjustment, ...]] = {
    ScenarioName.BASE: (),
    ScenarioName.UPSIDE: (
        Adjustment(Input.REVENUE_GROWTH, D("0.10"), "Upside: revenue grows 10 pp faster"),
        Adjustment(Input.GROSS_MARGIN, D("0.02"), "Upside: gross margin 2 pp higher"),
        Adjustment(Input.OPEX_GROWTH, D("-0.05"), "Upside: operating costs grow 5 pp slower"),
        Adjustment(Input.DEBTOR_DAYS, D(-10), "Upside: customers pay 10 days sooner"),
    ),
    ScenarioName.DOWNSIDE: (
        Adjustment(Input.REVENUE_GROWTH, D("-0.10"), "Downside: revenue grows 10 pp slower"),
        Adjustment(Input.GROSS_MARGIN, D("-0.02"), "Downside: gross margin 2 pp lower"),
        Adjustment(Input.OPEX_GROWTH, D("0.05"), "Downside: operating costs grow 5 pp faster"),
        Adjustment(Input.DEBTOR_DAYS, D(10), "Downside: customers pay 10 days later"),
    ),
}


def with_targets(
    scenario: ScenarioName,
    drivers: Mapping[DriverKey, Decimal],
    targets: Mapping[DriverKey, Target],
    adjustments: Sequence[Adjustment] | None = None,
) -> tuple[Adjustment, ...]:
    """The scenario's adjustments, with cited management targets setting the cases' levels.

    For a driver with a target the base case climbs to it (see ``target_ramp``); the upside
    runs at the target every year and the downside stays at the driver's value, in place of the
    symmetric adjustment of that input.
    """
    if adjustments is None:
        adjustments = DEFAULT_ADJUSTMENTS[scenario]
    if scenario is ScenarioName.BASE:
        return tuple(adjustments)
    levels: dict[Input, Adjustment] = {}
    for key, target in targets.items():
        driver = drivers.get(key)
        input_key = next((i for i, k in DRIVER_INPUTS.items() if k is key), None)
        if driver is None or input_key is None:
            continue
        what = DRIVER_SPECS[key].description.lower()
        if scenario is ScenarioName.UPSIDE:
            note = (
                f"Upside: {what} at the management target of "
                f"{format_value(key, target.value)} every year"
            )
            levels[input_key] = Adjustment(input_key, ZERO, note, target.value)
        else:
            note = (
                f"Downside: {what} stays at {format_value(key, driver)}, "
                f"without the climb to the {target.label} target"
            )
            levels[input_key] = Adjustment(input_key, ZERO, note, driver)
    kept = tuple(a for a in adjustments if a.input not in levels)
    return (*kept, *levels.values())


def _clamp(key: Input, value: Decimal) -> Decimal:
    spec = INPUT_SPECS[key]
    return max(spec.minimum, min(spec.maximum, value))


def scenario_inputs(
    base: ForecastInputs,
    scenario: ScenarioName,
    *,
    adjustments: Sequence[Adjustment] | None = None,
    overrides: Mapping[tuple[Input, str | None], Override] | None = None,
) -> ForecastInputs:
    """The inputs of ``scenario``: base values, adjusted, then the scenario's overrides.

    ``adjustments`` defaults to ``DEFAULT_ADJUSTMENTS[scenario]``. Raises ``ValueError`` for an
    override without a reason, out of range or for a year outside the forecast.
    """
    overrides = overrides or {}
    unknown = {label for _, label in overrides if label is not None} - set(base.years)
    if unknown:
        msg = f"Overrides for years outside the forecast: {', '.join(sorted(unknown))}"
        raise ValueError(msg)
    if adjustments is None:
        adjustments = DEFAULT_ADJUSTMENTS[scenario]
    moves = {a.input: a for a in adjustments}
    values: dict[Input, tuple[InputValue, ...]] = {}
    for key, row in base.values.items():
        adjusted = []
        for label, value in zip(base.years, row, strict=True):
            ov = overrides.get((key, label)) or overrides.get((key, None))
            if ov is not None:
                if not ov.reason.strip():
                    msg = "An override needs a reason"
                    raise ValueError(msg)
                check_input(key, ov.amount)
                adjusted.append(InputValue(ov.amount, InputOrigin.OVERRIDE, ov.reason, ov))
            elif (move := moves.get(key)) is not None:
                level = move.level if move.level is not None else value.value + move.delta
                moved = _clamp(key, level)
                adjusted.append(InputValue(moved, InputOrigin.SCENARIO, move.note))
            else:
                adjusted.append(value)
        values[key] = tuple(adjusted)
    return ForecastInputs(base.years, values, base.h1_revenue_share)


@dataclass(frozen=True, slots=True)
class ScenarioCheck:
    """Whether the cases are ordered as their names say (upside >= base >= downside)."""

    metric: str
    passed: bool
    detail: str


def ordering_checks(forecasts: Mapping[ScenarioName, Forecast]) -> list[ScenarioCheck]:
    """Upside should not end with less revenue or need more funding than the base; downside the
    reverse.

    A failure is not an error in the arithmetic: it means an override made a case contradict its
    name, which the reviewer should see.
    """
    order = (ScenarioName.UPSIDE, ScenarioName.BASE, ScenarioName.DOWNSIDE)
    present = [s for s in order if s in forecasts]
    revenue = [forecasts[s].years[-1][FLine.REVENUE] for s in present]
    funding = [forecasts[s].funding.peak_funding for s in present]
    out = []
    for metric, values, descending in (
        ("revenue in the last year", revenue, True),
        ("peak funding need", funding, False),
    ):
        ok = all(
            (a >= b if descending else a <= b) or abs(a - b) <= TOLERANCE
            for a, b in pairwise(values)
        )
        shown = ", ".join(f"{s.value} {v:,.0f}" for s, v in zip(present, values, strict=True))
        out.append(ScenarioCheck(metric, ok, shown))
    return out
