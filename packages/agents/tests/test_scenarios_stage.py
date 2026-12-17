import json
from dataclasses import replace
from decimal import Decimal
from pathlib import Path

import pytest

from agents.facts import FactRecord, load_report
from agents.forecast import DriverInput, ForecastConfig
from agents.forecast import run_stage as run_forecast
from agents.forecast.schemas import Commentary, CommentaryPoint
from agents.historicals import HistoricalsResult, build_stage
from agents.scenarios import run_stage, stage_output
from agents.scenarios.stage import facts, metrics
from agents.testing import FakeLLM
from fin_engine import DriverKey, Override, Target, baseline_drivers
from fin_engine.forecast import FLine, Input, InputOrigin
from fin_engine.scenarios import ScenarioName

REPORT = Path(__file__).parent / "fixtures" / "senus_annual_report_fy2026.json"
CONFIG = ForecastConfig(model="test-model")
D = Decimal


@pytest.fixture(scope="module")
def records() -> list[FactRecord]:
    return load_report(REPORT)


@pytest.fixture(scope="module")
def historicals(records: list[FactRecord]) -> HistoricalsResult:
    return build_stage(records)


@pytest.fixture(scope="module")
def drivers(historicals: HistoricalsResult) -> dict[DriverKey, DriverInput]:
    baseline = baseline_drivers(historicals.historicals, historicals.kpis)
    return {d.key: DriverInput(d.value, d.method.value) for d in baseline}


async def test_senus_cases_tie_and_are_ordered(
    records: list[FactRecord],
    historicals: HistoricalsResult,
    drivers: dict[DriverKey, DriverInput],
) -> None:
    base_overrides = {(Input.REVENUE_GROWTH, None): Override(D("0.5"), "2030 target", "cfo")}
    result = await run_stage(None, historicals, drivers, records, base_overrides=base_overrides)
    forecast = await run_forecast(None, historicals, drivers, records, overrides=base_overrides)
    # The base case is the approved forecast, number for number.
    assert result.base.forecast.years == forecast.forecast.years
    for case in result.cases.values():
        assert case.forecast.passed
    assert all(c.passed for c in result.ordering)
    base, up, down = (result.cases[s].forecast for s in ScenarioName)
    assert up.funding.peak_funding < base.funding.peak_funding < down.funding.peak_funding
    assert up.years[0][FLine.REVENUE] == D("998002") * D("1.6")
    growth = up.inputs.values[Input.REVENUE_GROWTH][0]
    assert growth.origin is InputOrigin.SCENARIO


async def test_scenario_overrides_reach_only_their_case(
    records: list[FactRecord],
    historicals: HistoricalsResult,
    drivers: dict[DriverKey, DriverInput],
) -> None:
    debt = {(Input.EQUITY_FUNDING_SHARE, None): Override(D(0), "bank facility", "cfo")}
    result = await run_stage(
        None,
        historicals,
        drivers,
        records,
        scenario_overrides={ScenarioName.DOWNSIDE: debt},
    )
    down = result.cases[ScenarioName.DOWNSIDE].forecast
    base = result.base.forecast
    assert down.funding.equity_raised == 0
    assert down.funding.peak_debt > 0
    assert down.years[-1][FLine.FUNDING_INTEREST] < 0
    assert base.funding.peak_debt == 0  # the base funds shortfalls with equity by default
    with pytest.raises(ValueError, match="base case"):
        await run_stage(
            None, historicals, drivers, records, scenario_overrides={ScenarioName.BASE: debt}
        )


async def test_payload_is_json_and_compares_the_cases(
    records: list[FactRecord],
    historicals: HistoricalsResult,
    drivers: dict[DriverKey, DriverInput],
) -> None:
    result = await run_stage(None, historicals, drivers, records)
    output = stage_output(result, records)
    payload = json.loads(json.dumps(output.payload))
    assert [s["name"] for s in payload["scenarios"]] == ["base", "upside", "downside"]
    summary = payload["scenarios"][2]["summary"]
    assert summary["last_year"] == "FY2031"
    assert Decimal(summary["peak_funding"]) > 0
    assert len(summary["ebitda_margin"].split(".")[1]) == 4  # a ratio, not cents
    assert len(summary["runway_months"].split(".")[1]) == 1
    assert payload["scenarios"][0]["adjustments"] == []
    assert payload["scenarios"][1]["forecast"]["funding"]["equity_raised"] is not None
    assert [c["name"] for c in payload["checks"]] == [
        "base_statements_tie",
        "upside_statements_tie",
        "downside_statements_tie",
    ]
    assert all(c["passed"] for c in payload["checks"])


async def test_commentary_compares_cases_with_computed_numbers(
    records: list[FactRecord],
    historicals: HistoricalsResult,
    drivers: dict[DriverKey, DriverInput],
) -> None:
    plain = await run_stage(None, historicals, drivers, records)
    table = metrics(plain)
    stated = facts(plain)
    assert any(f.startswith("Downside: cash falls below the minimum in") for f in stated)
    assert any("Upside assumption: Upside: revenue grows 10 pp faster" in f for f in stated)
    down_id = next(mid for mid, m in table.items() if m.name == "Downside peak funding need")
    good = CommentaryPoint(text=f"The downside needs up to {{{down_id}}} of funding.")
    typed = CommentaryPoint(text="The downside needs 9 million.")
    llm = FakeLLM().queue(Commentary(points=[good, typed]), Commentary(points=[good]))
    result = await run_stage(llm, historicals, drivers, records, config=CONFIG)
    assert len(llm.calls) == 2
    assert result.rejected == []
    assert result.commentary[0].startswith("The downside needs up to €")


async def test_a_failing_model_leaves_the_cases_standing(
    records: list[FactRecord],
    historicals: HistoricalsResult,
    drivers: dict[DriverKey, DriverInput],
) -> None:
    result = await run_stage(FakeLLM(), historicals, drivers, records, config=CONFIG)
    assert all(c.forecast.passed for c in result.cases.values())
    assert any(n.startswith("Commentary unavailable") for n in result.notes)


async def test_a_target_sets_the_upside_ramps_the_base_and_leaves_the_downside(
    records: list[FactRecord],
    historicals: HistoricalsResult,
    drivers: dict[DriverKey, DriverInput],
) -> None:
    target = Target(D("0.5"), 2030, "Senus 2030", (str(records[0].id),))
    growth = drivers[DriverKey.REVENUE_GROWTH]
    with_target = {**drivers, DriverKey.REVENUE_GROWTH: replace(growth, target=target)}
    result = await run_stage(None, historicals, with_target, records)
    rows = {s: result.cases[s].forecast.inputs.values[Input.REVENUE_GROWTH] for s in ScenarioName}
    assert [v.value for v in rows[ScenarioName.UPSIDE]] == [D("0.5")] * 5
    assert {v.value for v in rows[ScenarioName.DOWNSIDE]} == {growth.value}
    base = [v.value for v in rows[ScenarioName.BASE]]
    assert growth.value < base[0] < base[2] < base[3] == D("0.5")
    assert all(c.passed for c in result.ordering)
    out = stage_output(result, records)
    assert str(records[0].id) in out.payload["sources"]
    upside = next(s for s in out.payload["scenarios"] if s["name"] == "upside")
    level = next(a for a in upside["adjustments"] if a["input"] == "revenue_growth")
    assert level["level"] == "0.5"
