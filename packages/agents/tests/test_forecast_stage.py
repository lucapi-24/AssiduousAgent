import dataclasses
from decimal import Decimal
from pathlib import Path

import pytest

from agents.facts import FactRecord, load_report
from agents.forecast import DriverInput, ForecastConfig, run_stage, stage_output
from agents.forecast.schemas import Commentary, CommentaryPoint
from agents.forecast.stage import (
    Metric,
    facts,
    format_value,
    h1_revenue_share,
    metrics,
    render_point,
)
from agents.historicals import HistoricalsResult, build_stage
from agents.ingestion.schemas import CanonicalKey, FactKind, Statement
from agents.testing import FakeLLM
from fin_engine import DriverKey, Override, Unit, baseline_drivers
from fin_engine.forecast import FLine, Input

REPORT = Path(__file__).parent / "fixtures" / "senus_annual_report_fy2026.json"
CONFIG = ForecastConfig(model="test-model")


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


async def test_senus_forecast_ties_and_needs_funding(
    records: list[FactRecord],
    historicals: HistoricalsResult,
    drivers: dict[DriverKey, DriverInput],
) -> None:
    result = await run_stage(None, historicals, drivers, records)
    f = result.forecast
    assert f.passed, [c.detail for c in f.checks if not c.passed]
    assert f.actual.label == "FY2026"
    assert [y.label for y in f.years] == ["FY2027", "FY2028", "FY2029", "FY2030", "FY2031"]
    assert f.months[0].label == "Jul 2026"
    # Loss-making with little cash: the plan needs funding within the budget year.
    assert f.funding.first_funding_period is not None
    assert f.funding.runway_months is not None
    assert f.funding.runway_months < 12
    assert result.commentary == []

    out = stage_output(result, records)
    columns = out.payload["columns"]
    assert [c["kind"] for c in columns] == ["actual", *["forecast"] * 5]
    assert columns[0]["values"]["revenue"] == "998002.00"
    assert len(out.payload["budget"]["months"]) == 12
    growth = next(i for i in out.payload["inputs"] if i["key"] == "revenue_growth")
    assert growth["driver_method"] == "historical"
    assert {v["origin"] for v in growth["values"]} == {"driver"}
    assert any("funding" in w for w in out.warnings)


async def test_commentary_gets_timing_from_code_not_from_the_model(
    records: list[FactRecord],
    historicals: HistoricalsResult,
    drivers: dict[DriverKey, DriverInput],
) -> None:
    overrides = {(Input.REVENUE_GROWTH, None): Override(Decimal("0.5"), "2030 target", "cfo")}
    result = await run_stage(None, historicals, drivers, records, overrides=overrides)
    f = result.forecast
    stated = facts(f)
    assert "EBITDA first positive in: FY2031" in stated
    assert f"Cash would run out without new funding in: {f.funding.cash_out_period}" in stated
    assert any(s.startswith("Minimum cash is a buffer") for s in stated)
    # The runway counts to zero cash, not to the buffer, which already exceeds opening cash.
    assert f.funding.runway_months is not None
    assert f.funding.runway_months > 1
    names = [m.name for m in metrics(result).values()]
    assert "operating costs (cash, excl. cost of sales) FY2031" in names
    costs = next(m for m in metrics(result).values() if m.name.startswith("operating costs"))
    assert costs.value > 0


async def test_overrides_reach_the_forecast(
    records: list[FactRecord],
    historicals: HistoricalsResult,
    drivers: dict[DriverKey, DriverInput],
) -> None:
    overrides = {(Input.REVENUE_GROWTH, None): Override(Decimal("0.5"), "2030 target", "cfo")}
    result = await run_stage(None, historicals, drivers, records, overrides=overrides)
    assert result.forecast.years[0][FLine.REVENUE] == Decimal("998002") * Decimal("1.5")
    row = next(
        i for i in stage_output(result, records).payload["inputs"] if i["key"] == "revenue_growth"
    )
    assert row["values"][0]["override"] == {"reason": "2030 target", "author": "cfo"}


def test_interim_revenue_sets_the_budget_split(records: list[FactRecord]) -> None:
    revenue = next(
        r
        for r in records
        if r.fact.canonical_key is CanonicalKey.REVENUE
        and r.fact.kind is FactKind.LINE_ITEM
        and r.fact.statement is Statement.INCOME_STATEMENT
        and r.fact.period_end == "2026-06-30"
    )
    interim = dataclasses.replace(
        revenue,
        fact=revenue.fact.model_copy(update={"period_end": "2025-12-31", "period_months": 6}),
        amount=Decimal(399_200),
    )
    found = h1_revenue_share([*records, interim], revenue.period_end, Decimal(998_002))  # type: ignore[arg-type]
    assert found is not None
    assert found.source == str(interim.id)
    assert abs(found.share - Decimal("0.4")) < Decimal("0.001")
    assert h1_revenue_share(records, revenue.period_end, Decimal(998_002)) is None  # type: ignore[arg-type]


def test_values_are_formatted_for_people() -> None:
    assert format_value(Decimal("1234567"), Unit.AMOUNT, "EUR") == "€1.23m"
    assert format_value(Decimal("-98765.4"), Unit.AMOUNT, "GBP") == "-£99k"
    assert format_value(Decimal("950"), Unit.AMOUNT, "EUR") == "€950"
    assert format_value(Decimal("0.1923"), Unit.RATIO, None) == "19.2%"
    assert format_value(Decimal("54.4"), Unit.DAYS, None) == "54 days"


async def test_commentary_numbers_come_from_the_model_metrics(
    records: list[FactRecord],
    historicals: HistoricalsResult,
    drivers: dict[DriverKey, DriverInput],
) -> None:
    plain = await run_stage(None, historicals, drivers, records)
    table = metrics(plain)
    revenue_id = next(mid for mid, m in table.items() if m.name == "revenue FY2031")
    peak_id = next(mid for mid, m in table.items() if m.name == "peak funding need")
    good = CommentaryPoint(text=f"Revenue reaches {{{revenue_id}}} by FY2031 (from Jul 2026).")
    typed = CommentaryPoint(text="Revenue reaches €2.4m by FY2031.")
    fixed = CommentaryPoint(text=f"The plan needs up to {{{peak_id}}} of funding.")
    llm = FakeLLM().queue(Commentary(points=[good, typed]), Commentary(points=[good, fixed]))
    result = await run_stage(llm, historicals, drivers, records, config=CONFIG)
    assert len(llm.calls) == 2  # the typed number was sent back once
    assert "Problems with your previous answer" in llm.calls[1].content[0].text  # type: ignore[union-attr]
    assert result.rejected == []
    assert result.commentary[0].startswith("Revenue reaches €")
    assert "{" not in " ".join(result.commentary)


def test_render_point_rejects_typed_numbers_and_unknown_ids() -> None:
    table = {"M1": Metric("cash", Decimal(10), Unit.AMOUNT)}
    assert render_point("Cash is {M1} in Jan 2027 and FY2028, H2.", table, "EUR") == (
        "Cash is €10 in Jan 2027 and FY2028, H2."
    )
    with pytest.raises(ValueError, match="types a number"):
        render_point("Cash is 10 in FY2028", table, "EUR")
    with pytest.raises(ValueError, match="unknown metric"):
        render_point("Cash is {M9}", table, "EUR")


async def test_a_failing_model_leaves_the_forecast_standing(
    records: list[FactRecord],
    historicals: HistoricalsResult,
    drivers: dict[DriverKey, DriverInput],
) -> None:
    result = await run_stage(FakeLLM(), historicals, drivers, records, config=CONFIG)
    assert result.forecast.passed
    assert any(n.startswith("Commentary unavailable") for n in result.notes)
