from decimal import Decimal

import pytest

from fin_engine import DriverKey, Override
from fin_engine.forecast import FLine, Input, InputOrigin, build_forecast, resolve_inputs
from fin_engine.scenarios import (
    DEFAULT_ADJUSTMENTS,
    Adjustment,
    ScenarioName,
    ordering_checks,
    scenario_inputs,
)
from fin_engine.testing import SMALL_COMPANY_DRIVERS as DRIVERS
from fin_engine.testing import small_company_year as last_year

D = Decimal


def base_inputs(**kwargs):  # type: ignore[no-untyped-def]
    inputs, _ = resolve_inputs(last_year(), DRIVERS, **kwargs)
    return inputs


def test_base_is_the_forecast_unchanged() -> None:
    base = base_inputs()
    assert scenario_inputs(base, ScenarioName.BASE) == base


def test_adjustments_move_the_base_and_are_labelled() -> None:
    base = base_inputs()
    up = scenario_inputs(base, ScenarioName.UPSIDE)
    down = scenario_inputs(base, ScenarioName.DOWNSIDE)
    assert up.at(Input.REVENUE_GROWTH, 0) == D("0.30")
    assert down.at(Input.REVENUE_GROWTH, 0) == D("0.10")
    assert down.at(Input.DEBTOR_DAYS, 4) == D(83)
    growth = up.values[Input.REVENUE_GROWTH][0]
    assert growth.origin is InputOrigin.SCENARIO
    assert "10 pp" in growth.note
    # Inputs without an adjustment keep the base value and origin.
    assert up.values[Input.TAX_RATE] == base.values[Input.TAX_RATE]


def test_adjustments_stay_within_the_input_range() -> None:
    base = base_inputs(
        overrides={(Input.GROSS_MARGIN, None): Override(D("0.99"), "software", "cfo")}
    )
    up = scenario_inputs(base, ScenarioName.UPSIDE)
    assert up.at(Input.GROSS_MARGIN, 0) == D(1)  # not 101%


def test_scenario_overrides_win_over_adjustments() -> None:
    base = base_inputs()
    overrides = {
        (Input.REVENUE_GROWTH, None): Override(D("0.5"), "contract win", "cfo"),
        (Input.REVENUE_GROWTH, "FY2028"): Override(D("0.8"), "launch", "cfo"),
    }
    up = scenario_inputs(base, ScenarioName.UPSIDE, overrides=overrides)
    values = [v.value for v in up.values[Input.REVENUE_GROWTH]]
    assert values == [D("0.5"), D("0.8"), D("0.5"), D("0.5"), D("0.5")]
    assert up.values[Input.REVENUE_GROWTH][1].origin is InputOrigin.OVERRIDE


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({(Input.TAX_RATE, None): Override(D(2), "typo", "cfo")}, "outside"),
        ({(Input.TAX_RATE, None): Override(D("0.2"), " ", "cfo")}, "reason"),
        ({(Input.TAX_RATE, "FY2040"): Override(D("0.2"), "later", "cfo")}, "outside the forecast"),
    ],
)
def test_invalid_scenario_overrides_are_rejected(
    overrides: dict[tuple[Input, str | None], Override], message: str
) -> None:
    with pytest.raises(ValueError, match=message):
        scenario_inputs(base_inputs(), ScenarioName.DOWNSIDE, overrides=overrides)


def test_every_scenario_ties_and_cases_are_ordered() -> None:
    actual = last_year(cash=100)
    burning = {**DRIVERS, DriverKey.OPEX_GROWTH: D("0.4")}
    base, _ = resolve_inputs(actual, burning)
    forecasts = {s: build_forecast(actual, scenario_inputs(base, s)) for s in ScenarioName}
    for f in forecasts.values():
        assert f.passed, [c.detail for c in f.checks if not c.passed]
    up, mid, down = (forecasts[ScenarioName(s)] for s in ("upside", "base", "downside"))
    revenue = [f.years[-1][FLine.REVENUE] for f in (up, mid, down)]
    assert revenue == sorted(revenue, reverse=True)
    assert len(set(revenue)) == 3
    assert down.funding.peak_funding > mid.funding.peak_funding > up.funding.peak_funding
    assert all(c.passed for c in ordering_checks(forecasts))


def test_an_override_that_contradicts_the_case_is_flagged() -> None:
    actual = last_year(cash=100)
    base, _ = resolve_inputs(actual, DRIVERS)
    worse = [Adjustment(Input.REVENUE_GROWTH, D("-0.5"), "mislabelled")]
    forecasts = {
        ScenarioName.BASE: build_forecast(actual, base),
        ScenarioName.UPSIDE: build_forecast(
            actual, scenario_inputs(base, ScenarioName.UPSIDE, adjustments=worse)
        ),
    }
    revenue = next(c for c in ordering_checks(forecasts) if c.metric.startswith("revenue"))
    assert not revenue.passed
    assert "upside" in revenue.detail


def test_default_adjustments_are_symmetric() -> None:
    up = {a.input: a.delta for a in DEFAULT_ADJUSTMENTS[ScenarioName.UPSIDE]}
    down = {a.input: a.delta for a in DEFAULT_ADJUSTMENTS[ScenarioName.DOWNSIDE]}
    assert up.keys() == down.keys()
    assert all(up[k] == -down[k] for k in up)
