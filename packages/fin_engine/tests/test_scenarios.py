from decimal import Decimal

import pytest

from fin_engine import DriverKey, Override, Target
from fin_engine.forecast import (
    FLine,
    Input,
    InputOrigin,
    build_forecast,
    resolve_inputs,
    target_ramp,
)
from fin_engine.scenarios import (
    DEFAULT_ADJUSTMENTS,
    Adjustment,
    ScenarioName,
    ordering_checks,
    scenario_inputs,
    with_targets,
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


TARGET = Target(D("0.5"), 2030, "Senus 2030: revenue CAGR of at least 50%", ("fact-1",))


def test_a_target_ramps_the_base_case_and_holds_after_its_year() -> None:
    base = base_inputs(targets={DriverKey.REVENUE_GROWTH: TARGET})
    row = base.values[Input.REVENUE_GROWTH]
    # From 20% in FY2026 to 50% by FY2030 in four even steps, then held for FY2031.
    assert [v.value for v in row] == [D("0.275"), D("0.35"), D("0.425"), D("0.5"), D("0.5")]
    assert {v.origin for v in row} == {InputOrigin.RAMP}
    assert row[0].note == "Climbs from 20.0% to the 50.0% target by FY2030"


def test_an_override_wins_over_the_ramp() -> None:
    base = base_inputs(
        targets={DriverKey.REVENUE_GROWTH: TARGET},
        overrides={(Input.REVENUE_GROWTH, "FY2028"): Override(D("0.3"), "slower", "cfo")},
    )
    row = base.values[Input.REVENUE_GROWTH]
    assert row[1].origin is InputOrigin.OVERRIDE
    assert row[1].value == D("0.3")
    assert row[0].origin is InputOrigin.RAMP


def test_a_target_already_due_applies_from_the_first_year() -> None:
    late = Target(D("0.5"), 2025, "old target", ("fact-1",))
    assert target_ramp(D("0.2"), late, 2026, [2027, 2028]) == [D("0.5"), D("0.5")]


def test_targets_set_the_upside_and_downside_levels() -> None:
    targets = {DriverKey.REVENUE_GROWTH: TARGET}
    base = base_inputs(targets=targets)
    up_moves = with_targets(ScenarioName.UPSIDE, DRIVERS, targets)
    down_moves = with_targets(ScenarioName.DOWNSIDE, DRIVERS, targets)
    up = scenario_inputs(base, ScenarioName.UPSIDE, adjustments=up_moves)
    down = scenario_inputs(base, ScenarioName.DOWNSIDE, adjustments=down_moves)
    assert [up.at(Input.REVENUE_GROWTH, i) for i in range(5)] == [D("0.5")] * 5
    assert [down.at(Input.REVENUE_GROWTH, i) for i in range(5)] == [D("0.2")] * 5
    assert "management target of 50.0%" in up.values[Input.REVENUE_GROWTH][0].note
    assert "without the climb to the FY2030 target" in down.values[Input.REVENUE_GROWTH][0].note
    # The other adjustments still apply.
    assert up.at(Input.GROSS_MARGIN, 0) == D("0.82")
    assert with_targets(ScenarioName.BASE, DRIVERS, targets) == ()
    assert (
        with_targets(ScenarioName.UPSIDE, DRIVERS, {}) == DEFAULT_ADJUSTMENTS[ScenarioName.UPSIDE]
    )
