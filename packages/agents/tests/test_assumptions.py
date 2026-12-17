import dataclasses
import uuid
from decimal import Decimal
from pathlib import Path

import pytest

from agents.assumptions import AssumptionsConfig, apply_overrides, citation_check, run_stage
from agents.assumptions.schemas import DriverProposal, DriverReview, RiskNote
from agents.assumptions.stage import evidence, stage_output
from agents.facts import FactRecord, load_report
from agents.historicals import HistoricalsResult, build_stage
from agents.ingestion.schemas import FactKind
from agents.testing import FakeLLM
from fin_engine import DriverKey, Method, Override

REPORT = Path(__file__).parent / "fixtures" / "senus_annual_report_fy2026.json"
CONFIG = AssumptionsConfig(model="test-model")


@pytest.fixture(scope="module")
def records() -> list[FactRecord]:
    return load_report(REPORT)


@pytest.fixture(scope="module")
def historicals(records: list[FactRecord]) -> HistoricalsResult:
    return build_stage(records)


def _ids(records: list[FactRecord]) -> list[str]:
    return list(evidence(records, CONFIG.max_evidence))


async def test_without_a_model_drivers_come_from_historicals(
    records: list[FactRecord], historicals: HistoricalsResult
) -> None:
    result = await run_stage(None, historicals, records, CONFIG)
    assert {d.method for d in result.drivers} == {Method.HISTORICAL}
    assert citation_check(result.drivers, records).passed


async def test_valid_proposals_are_applied_with_citations(
    records: list[FactRecord], historicals: HistoricalsResult
) -> None:
    fid = _ids(records)[0]
    review = DriverReview(
        proposals=[
            DriverProposal(
                driver=DriverKey.INVESTMENT_TO_REVENUE,
                value="5",
                rationale="FY2026 includes the Loamin acquisition, a one-off",
                fact_ids=[fid],
            ),
            DriverProposal(
                driver=DriverKey.CUSTOMER_COUNT, value="138", rationale="x", fact_ids=[fid]
            ),
        ],
        risks=[RiskNote(text="Funding needed", fact_ids=[fid])],
    )
    llm = FakeLLM().queue(review)
    result = await run_stage(llm, historicals, records, CONFIG)
    drivers = {d.key: d for d in result.drivers}
    capex = drivers[DriverKey.INVESTMENT_TO_REVENUE]
    assert capex.value == Decimal("0.05")  # percent converted to a ratio
    assert capex.method is Method.JUDGEMENT  # 5 % is not printed in the cited fact
    assert any("judgement" in w for w in capex.warnings)
    assert capex.baseline is not None
    assert capex.baseline > 2
    assert capex.sources == (str(evidence(records, CONFIG.max_evidence)[fid].id),)
    assert drivers[DriverKey.CUSTOMER_COUNT].baseline is None  # new driver
    assert result.risks
    assert not result.rejected
    assert len(llm.calls) == 1
    out = stage_output(result, records)
    assert out.payload["checks"][0]["passed"]


async def test_invalid_proposals_are_sent_back_once_then_dropped(
    records: list[FactRecord], historicals: HistoricalsResult
) -> None:
    bad = DriverReview(
        proposals=[
            DriverProposal(
                driver=DriverKey.REVENUE_GROWTH, value="50", rationale="target", fact_ids=["F999"]
            ),
            DriverProposal(
                driver=DriverKey.GROSS_MARGIN, value="high", rationale="?", fact_ids=["F1"]
            ),
        ],
        risks=[],
    )
    llm = FakeLLM().queue(bad, bad)
    result = await run_stage(llm, historicals, records, CONFIG)
    assert len(llm.calls) == 2
    second_prompt = llm.calls[1].content[0]
    assert "F999" in getattr(second_prompt, "text", "")
    assert len(result.rejected) == 2
    assert {d.method for d in result.drivers} == {Method.HISTORICAL}


async def test_out_of_range_value_is_rejected(
    records: list[FactRecord], historicals: HistoricalsResult
) -> None:
    fid = _ids(records)[0]
    review = DriverReview(
        proposals=[
            DriverProposal(
                driver=DriverKey.GROSS_MARGIN, value="250", rationale="typo", fact_ids=[fid]
            )
        ],
        risks=[],
    )
    result = await run_stage(FakeLLM().queue(review, review), historicals, records, CONFIG)
    assert any("outside" in e for e in result.rejected)


async def test_overrides(records: list[FactRecord], historicals: HistoricalsResult) -> None:
    result = await run_stage(None, historicals, records, CONFIG)
    updated = apply_overrides(
        result.drivers, {DriverKey.REVENUE_GROWTH: Override(Decimal("0.5"), "2030 plan", "cfo")}
    )
    growth = next(d for d in updated if d.key is DriverKey.REVENUE_GROWTH)
    assert growth.method is Method.OVERRIDE
    assert growth.override is not None
    with pytest.raises(ValueError, match="No driver"):
        apply_overrides(
            result.drivers, {DriverKey.HEADCOUNT: Override(Decimal(10), "count", "cfo")}
        )


def test_evidence_only_has_citable_narrative_and_kpis(records: list[FactRecord]) -> None:
    facts = evidence(records, 2)
    assert list(facts) == ["F1", "F2"]
    assert all(r.fact.kind.value in {"narrative", "kpi"} for r in facts.values())


async def test_value_printed_in_the_cited_fact_counts_as_document(
    records: list[FactRecord], historicals: HistoricalsResult
) -> None:
    target = records[0].fact.model_copy(
        update={
            "kind": FactKind.NARRATIVE,
            "quote": "Senus 2030 targets revenue CAGR of 50%+",
            "text": "Revenue CAGR target of 50% to 2030",
        }
    )
    record = dataclasses.replace(records[0], id=uuid.uuid4(), fact=target)
    with_target = [record, *records]
    fid = next(k for k, r in evidence(with_target, CONFIG.max_evidence).items() if r is record)
    review = DriverReview(
        proposals=[
            DriverProposal(
                driver=DriverKey.REVENUE_GROWTH, value="50", rationale="2030", fact_ids=[fid]
            )
        ],
        risks=[],
    )
    result = await run_stage(FakeLLM().queue(review), historicals, with_target, CONFIG)
    growth = next(d for d in result.drivers if d.key is DriverKey.REVENUE_GROWTH)
    assert (growth.value, growth.method, growth.warnings) == (Decimal("0.5"), Method.DOCUMENT, ())


def _with_target_fact(records: list[FactRecord], quote: str) -> tuple[list[FactRecord], str]:
    fact = records[0].fact.model_copy(
        update={"kind": FactKind.NARRATIVE, "quote": quote, "text": "Senus 2030 growth target"}
    )
    record = dataclasses.replace(records[0], id=uuid.uuid4(), fact=fact)
    with_target = [record, *records]
    fid = next(k for k, r in evidence(with_target, CONFIG.max_evidence).items() if r is record)
    return with_target, fid


async def test_a_management_target_is_kept_beside_the_driver(
    records: list[FactRecord], historicals: HistoricalsResult
) -> None:
    with_target, fid = _with_target_fact(
        records,
        "Senus 2030 is the Company's 5-year (2026 - 2030) strategy to grow sales at a compound "
        "annual growth rate of no less than 50%.",
    )
    review = DriverReview(
        proposals=[
            DriverProposal(
                driver=DriverKey.REVENUE_GROWTH,
                value="50",
                target_year=2030,
                rationale="Senus 2030 strategy",
                fact_ids=[fid],
            )
        ],
        risks=[],
    )
    result = await run_stage(FakeLLM().queue(review), historicals, with_target, CONFIG)
    growth = next(d for d in result.drivers if d.key is DriverKey.REVENUE_GROWTH)
    assert growth.method is Method.HISTORICAL  # the driver keeps its computed value
    assert growth.target is not None
    assert (growth.target.value, growth.target.label) == (Decimal("0.5"), "FY2030")
    assert not result.rejected
    out = stage_output(result, with_target)
    driver = next(d for d in out.payload["drivers"] if d["key"] == "revenue_growth")
    assert driver["target"]["year"] == "FY2030"
    assert str(with_target[0].id) in out.payload["sources"]


@pytest.mark.parametrize(
    ("value", "year", "error"),
    [
        ("60", 2030, "printed"),  # not the number in the quote
        ("50", 2026, "must be after FY2026"),  # the last actual year
        ("50", 2045, "within 10 years"),
    ],
)
async def test_invalid_targets_are_rejected(
    records: list[FactRecord], historicals: HistoricalsResult, value: str, year: int, error: str
) -> None:
    with_target, fid = _with_target_fact(records, "Revenue CAGR of no less than 50% to 2030")
    proposal = DriverProposal(
        driver=DriverKey.REVENUE_GROWTH,
        value=value,
        target_year=year,
        rationale="target",
        fact_ids=[fid],
    )
    review = DriverReview(proposals=[proposal], risks=[])
    llm = FakeLLM().queue(review).queue(review)
    result = await run_stage(llm, historicals, with_target, CONFIG)
    growth = next(d for d in result.drivers if d.key is DriverKey.REVENUE_GROWTH)
    assert growth.target is None
    assert any(error in e for e in result.rejected)
