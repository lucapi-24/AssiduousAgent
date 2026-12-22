import asyncio
import json
from dataclasses import replace
from datetime import date
from decimal import Decimal
from io import BytesIO
from pathlib import Path
from typing import Any

import pytest
from pptx import Presentation

from agents.assumptions import AssumptionsConfig
from agents.assumptions import run_stage as run_assumptions
from agents.assumptions import stage_output as assumptions_output
from agents.facts import FactRecord, load_report
from agents.forecast import DriverInput
from agents.forecast.schemas import CommentaryPoint
from agents.historicals import build_stage
from agents.historicals import stage_output as historicals_output
from agents.report import (
    ApprovedPlan,
    Deck,
    PlanError,
    ReportConfig,
    build,
    edit,
    narrative_from_payload,
    render,
    run_stage,
    stage_output,
)
from agents.report.content import document_label
from agents.report.schemas import ReportNarrative, RiskPoint
from agents.report.spec import Layout
from agents.report.stage import metrics
from agents.scenarios import run_stage as run_scenarios
from agents.scenarios import stage_output as scenarios_output
from agents.testing import FakeLLM

REPORT = Path(__file__).parent / "fixtures" / "senus_annual_report_fy2026.json"
CONFIG = ReportConfig(model="test-model")


@pytest.fixture(scope="module")
def records() -> list[FactRecord]:
    return load_report(REPORT)


@pytest.fixture(scope="module")
def plan(records: list[FactRecord]) -> ApprovedPlan:
    historicals = build_stage(records)
    assumptions = asyncio.run(run_assumptions(None, historicals, records, AssumptionsConfig()))
    drivers = {d.key: DriverInput(d.value, d.method.value) for d in assumptions.drivers}
    scenarios = asyncio.run(run_scenarios(None, historicals, drivers, records))

    def stored(payload: dict[str, Any]) -> dict[str, Any]:
        result: dict[str, Any] = json.loads(json.dumps(payload))  # as kept in the database
        return result

    document = str(records[0].document_id)
    return ApprovedPlan(
        company="Senus PLC",
        historicals=stored(historicals_output(historicals, records).payload),
        assumptions=stored(assumptions_output(assumptions, records).payload),
        scenarios=stored(scenarios_output(scenarios, records).payload),
        prepared_on=date(2026, 12, 16),
        documents={document: "Annual Report FY2026"},
    )


def _texts(deck: Deck) -> str:
    return json.dumps(deck.model_dump(mode="json"), ensure_ascii=False)


def test_deck_explains_assumptions_risks_and_scenarios(plan: ApprovedPlan) -> None:
    result = build(plan)
    deck = result.deck
    assert [s.title for s in deck.slides] == [
        "Senus PLC: five-year plan and funding",
        "Key assumptions",
        "Differences between scenarios",
        "Risks and funding",
    ]
    base = next(s for s in plan.scenarios["scenarios"] if s["name"] == "base")
    last = base["forecast"]["columns"][-1]
    revenue = Decimal(last["values"]["revenue"])
    # Tile shows the approved base-case revenue of the last forecast year.
    tile = deck.slides[0].tiles[0]
    assert tile.label == f"Revenue {last['label']}"
    assert tile.value == f"€{revenue / 1_000_000:,.2f}m"
    # Key assumptions: value, why, and the page it comes from.
    assumptions = deck.slides[1].table
    assert assumptions is not None
    assert assumptions.columns == ["Assumption", "Base case", "Why", "Source"]
    growth = assumptions.rows[0]
    assert growth.label == "Revenue growth"
    assert growth.cells[1] == "Keeps the FY2026 actual"
    assert growth.cells[2].startswith("Annual Report FY2026, p. ")
    buffer = next(r for r in assumptions.rows if r.label == "Minimum cash buffer")
    assert buffer.cells[1].startswith("Keep one month")
    equity = next(r for r in assumptions.rows if r.label == "Share funded by equity")
    assert "set 0%" not in equity.cells[1]  # hints for the app stay out of the deck
    # Scenarios: what each case changes, then what it leads to.
    scenarios = deck.slides[2].table
    assert scenarios is not None
    assert scenarios.columns[1:] == ["Base", "Upside", "Downside"]
    labels = [r.label for r in scenarios.rows]
    assert labels[:4] == ["Revenue growth", "Gross margin", "Operating cost growth", "Debtor days"]
    assert labels[4:] == [
        "Outcome in FY2031",
        "Revenue",
        "EBITDA",
        "EBITDA positive from",
        "Funding need",
    ]
    assert scenarios.rows[0].cells == ["19.2%", "29.2%", "9.2%"]
    assert deck.slides[2].layout is Layout.SIDE_BY_SIDE
    assert all(o == "code" for o in result.origins.values())


def test_charts_say_what_the_tables_say(plan: ApprovedPlan) -> None:
    deck = build(plan).deck
    chart = deck.slides[2].chart
    assert chart is not None
    peaks = {
        s["label"]: float(s["summary"]["peak_funding"]) / 1_000_000
        for s in plan.scenarios["scenarios"]
    }
    # Funding needed to date ends at each case's funding need (in millions).
    for series in chart.series:
        last = series.values[-1]
        assert last is not None
        assert last == pytest.approx(peaks[series.name], abs=0.01)
    summary_chart = deck.slides[0].chart
    assert summary_chart is not None
    assert summary_chart.title == "Revenue and EBITDA (€m)"


def test_slides_keep_text_short(plan: ApprovedPlan) -> None:
    result = build(plan)
    deck = result.deck
    funding = deck.slides[3]
    # The funding ask is the slide's message; the points underneath are risks only.
    assert funding.takeaway == result.narrative.funding[0]
    assert funding.bullets == result.narrative.risks
    assert len(result.narrative.funding) == 1
    assert deck.slides[1].bullets == []
    assert deck.slides[2].bullets == []
    # Losses are described by their share of revenue (in this fixture costs outgrow revenue).
    assert deck.slides[0].tiles[1].note == "losses grow from 68.2% to 156% of revenue"
    assert "€998k" in _texts(deck)
    assert "998,002" not in _texts(deck)


def _with_risk(plan: ApprovedPlan) -> ApprovedPlan:
    fact = next(iter(plan.assumptions["sources"]))
    risks = [{"text": "Customers may delay orders", "sources": [fact]}]
    return replace(plan, assumptions={**plan.assumptions, "risks": risks})


def test_risks_cite_their_page(plan: ApprovedPlan) -> None:
    result = build(_with_risk(plan))
    assert result.narrative.risks[0].startswith("Customers may delay orders (Annual Report ")
    assert result.deck.slides[3].bullets[0] == result.narrative.risks[0]


def test_documents_are_named_for_a_board() -> None:
    assert (
        document_label("interim_results", date(2025, 12, 31), "Senus_HY_PR_V19-FINAL.pdf")
        == "Half-year results Dec 2025"
    )
    assert document_label("annual_report", date(2026, 6, 30), "x.pdf") == "Annual report FY2026"
    assert document_label("annual_report", None, "x.pdf") == "Annual report"
    assert document_label("other", None, "Board pack.pdf") == "Board pack"


def test_checks_and_payload_round_trip(plan: ApprovedPlan) -> None:
    output = stage_output(build(plan))
    payload = json.loads(json.dumps(output.payload))
    assert {c["name"]: c["passed"] for c in payload["checks"]} == {
        "deck_under_five_slides": True,
        "plan_checks_pass": True,
        "drivers_cited": True,
    }
    deck = Deck.model_validate(payload["deck"])
    assert deck.company == "Senus PLC"
    narrative, origins = narrative_from_payload(payload)
    assert narrative.summary == payload["narrative"]["summary"]
    assert origins["headline"] == "code"


def test_incomplete_plan_is_refused(plan: ApprovedPlan) -> None:
    scenarios = {**plan.scenarios, "scenarios": plan.scenarios["scenarios"][:1]}
    broken = ApprovedPlan(
        plan.company, plan.historicals, plan.assumptions, scenarios, plan.prepared_on
    )
    with pytest.raises(PlanError, match="upside, downside"):
        build(broken)


async def test_narrative_numbers_are_inserted_by_code(plan: ApprovedPlan) -> None:
    table = metrics(build(plan).figures)
    need = next(mid for mid, m in table.items() if m.name == "Base case peak funding need")
    point = CommentaryPoint
    typed = ReportNarrative(
        headline=f"The plan needs {{{need}}} of new equity.",
        summary=[point(text="Revenue reaches 2.4 million.")],  # a typed number
        funding=[point(text=f"Raise {{{need}}} from Jul 2026.")],
        risks=[RiskPoint(text="Orders may slip.", risk_id="R1"), RiskPoint(text="Costs.")],
    )
    fixed = typed.model_copy(update={"summary": [point(text="Revenue keeps growing.")]})
    llm = FakeLLM().queue(typed, fixed)
    result = await run_stage(llm, _with_risk(plan), CONFIG)
    assert result.narrative.risks[0].startswith("Orders may slip (Annual Report FY2026, p. ")
    assert result.narrative.risks[1] == "Costs."
    assert len(llm.calls) == 2
    assert result.rejected == []
    assert result.narrative.headline.startswith("The plan needs €")
    assert result.narrative.funding == [result.narrative.funding[0]]
    assert "{M" not in _texts(result.deck)
    assert result.origins == dict.fromkeys(("headline", "summary", "funding", "risks"), "model")
    assert result.deck.slides[0].takeaway == result.narrative.headline


async def test_sections_the_model_gets_wrong_keep_the_code_text(plan: ApprovedPlan) -> None:
    point = CommentaryPoint
    bad = ReportNarrative(
        headline="Needs 12 million.",
        summary=[point(text="Fine words.")],
        funding=[point(text="{M999} soon.")],
        risks=[RiskPoint(text="Costs may rise.")],
    )
    result = await run_stage(FakeLLM().queue(bad, bad), plan, CONFIG)
    code = build(plan).narrative
    assert result.narrative.headline == code.headline
    assert result.narrative.funding == code.funding
    assert result.narrative.summary == ["Fine words."]
    assert result.origins["headline"] == "code"
    assert len(result.rejected) == 2


async def test_a_failing_model_leaves_the_deck_standing(plan: ApprovedPlan) -> None:
    result = await run_stage(FakeLLM(), plan, CONFIG)
    assert len(result.deck.slides) == 4
    assert any(n.startswith("Narrative unavailable") for n in result.notes)


def test_a_person_can_rewrite_the_narrative(plan: ApprovedPlan) -> None:
    result = build(plan)
    edit(result, {"headline": " Raise now. ", "risks": ["Churn", " "]}, "Luca")
    assert result.narrative.headline == "Raise now."
    assert result.narrative.risks == ["Churn"]
    assert result.origins["headline"] == "edited"
    assert result.origins["summary"] == "code"
    assert result.edited_by == "Luca"
    assert stage_output(result).payload["narrative"]["edited_by"] == "Luca"


def test_rendered_file_is_a_four_slide_deck_with_native_charts(plan: ApprovedPlan) -> None:
    deck = build(plan).deck
    prs = Presentation(BytesIO(render(deck)))
    assert len(prs.slides) == 4
    texts = [
        "\n".join(s.text_frame.text for s in slide.shapes if s.has_text_frame)
        for slide in prs.slides
    ]
    assert deck.slides[0].takeaway in texts[0]
    charts = [s for slide in prs.slides for s in slide.shapes if s.has_chart]
    tables = [s for slide in prs.slides for s in slide.shapes if s.has_table]
    assert len(charts) == 2
    assert len(tables) == 2
    first_table = tables[0].table
    assert first_table.cell(1, 0).text == "Revenue growth"
