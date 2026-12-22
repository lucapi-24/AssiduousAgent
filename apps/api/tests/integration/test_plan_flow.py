"""Plan run end to end: historicals → approval → drivers → overrides, on the Senus extraction."""

import json
from io import BytesIO
from pathlib import Path
from typing import Any
from uuid import UUID

import httpx
import pytest
from openpyxl import Workbook, load_workbook
from pptx import Presentation
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agents.assumptions import AssumptionsConfig
from agents.assumptions.schemas import DriverProposal, DriverReview, RiskNote
from agents.facts import records_from_report
from agents.forecast.schemas import Commentary, CommentaryPoint
from agents.ingestion.schemas import DocumentType
from agents.testing import FakeLLM
from assiduous_api.core.config import Settings
from assiduous_api.models import Document, DocumentStatus, ExtractedFact, User
from assiduous_api.services.jobs import WAKE_JOB, claim_next
from assiduous_api.services.planning import run_plan_stage
from fin_engine import DriverKey

from .conftest import FakeQueue, auth, make_user

pytestmark = pytest.mark.integration

REPORT = (
    Path(__file__).parents[4]
    / "packages"
    / "agents"
    / "tests"
    / "fixtures"
    / "senus_annual_report_fy2026.json"
)
COMPANY = {"name": "Senus PLC", "currency": "EUR", "fiscal_year_end_month": 6}
CONFIG = AssumptionsConfig(model="test-model")


async def _company_with_facts(
    client: httpx.AsyncClient,
    sessionmaker: async_sessionmaker[AsyncSession],
    headers: dict[str, str],
    user: User,
) -> str:
    """A company with the Senus annual report already processed (as the worker would store it)."""
    company_id = (await client.post("/companies", json=COMPANY, headers=headers)).json()["id"]
    raw = json.loads(REPORT.read_text(encoding="utf-8"))
    async with sessionmaker() as session:
        document = Document(
            company_id=UUID(company_id),
            uploaded_by_id=user.id,
            filename="senus-ar-fy2026.pdf",
            content_type="application/pdf",
            size_bytes=1,
            sha256="0" * 64,
            storage_key="test/senus.pdf",
            status=DocumentStatus.PROCESSED,
            page_count=31,
            document_type=DocumentType.ANNUAL_REPORT,
            classification=raw["classification"],
        )
        session.add(document)
        await session.flush()
        for record in records_from_report(raw, document_key="senus"):
            f = record.fact
            session.add(
                ExtractedFact(
                    document_id=document.id,
                    page_number=f.page_number,
                    kind=f.kind.value,
                    statement=f.statement.value,
                    canonical_key=f.canonical_key.value,
                    label=f.label,
                    period_end=record.period_end,
                    period_months=f.period_months,
                    printed_value=f.value,
                    value=record.amount,
                    unit=f.unit,
                    scale=f.scale.value,
                    quote=f.quote,
                    text=f.text,
                    verification=record.status,
                )
            )
        await session.commit()
    return company_id


async def _run_queued(
    queue: FakeQueue, sessionmaker: async_sessionmaker[AsyncSession], llm: FakeLLM | None = None
) -> None:
    assert queue.jobs.pop()[0] == WAKE_JOB
    claim = await claim_next(sessionmaker)
    assert claim is not None
    await run_plan_stage(
        claim.target_id,
        sessionmaker=sessionmaker,
        llm=llm or FakeLLM(),
        config=CONFIG,
        finish=claim.finish,
    )


def _stage(detail: dict[str, Any], name: str) -> dict[str, Any]:
    return next(s for s in detail["stages"] if s["stage"] == name)


async def test_plan_run_from_historicals_to_overridden_drivers(
    client: httpx.AsyncClient,
    sessionmaker: async_sessionmaker[AsyncSession],
    settings: Settings,
    queue: FakeQueue,
) -> None:
    user = await make_user(sessionmaker)
    headers = auth(user, settings)
    empty = (await client.post("/companies", json=COMPANY, headers=headers)).json()["id"]
    assert (await client.post(f"/companies/{empty}/plan-runs", headers=headers)).status_code == 409

    company_id = await _company_with_facts(client, sessionmaker, headers, user)
    started = await client.post(f"/companies/{company_id}/plan-runs", headers=headers)
    assert started.status_code == 202
    run_id = started.json()["id"]
    assert _stage(started.json(), "historicals")["status"] == "pending"

    # Historicals: no model involved.
    await _run_queued(queue, sessionmaker)
    detail = (await client.get(f"/plan-runs/{run_id}", headers=headers)).json()
    historicals = _stage(detail, "historicals")
    assert historicals["status"] == "awaiting_review"
    assert all(c["passed"] for c in historicals["checks"])
    years = historicals["output"]["payload"]["years"]
    assert [y["label"] for y in years] == ["FY2024", "FY2025", "FY2026"]
    assert historicals["output"]["citations"]
    events = (
        await client.get(f"/plan-runs/{run_id}/stages/historicals/events", headers=headers)
    ).json()
    assert [e["type"] for e in events][-1] == "completed"

    # Approve: the assumptions stage starts and the model reviews the drivers.
    approved = await client.post(f"/plan-runs/{run_id}/approve", json={}, headers=headers)
    assert approved.status_code == 200
    assert approved.json()["current_stage"] == "assumptions"
    fact_id = "F1"
    review = DriverReview(
        proposals=[
            DriverProposal(
                driver=DriverKey.INVESTMENT_TO_REVENUE,
                value="5",
                rationale="FY2026 includes an acquisition",
                fact_ids=[fact_id],
            )
        ],
        risks=[RiskNote(text="Short runway", fact_ids=[fact_id])],
    )
    await _run_queued(queue, sessionmaker, FakeLLM().queue(review))
    drivers = (await client.get(f"/plan-runs/{run_id}/drivers", headers=headers)).json()
    by_key = {d["driver"]: d for d in drivers}
    capex = by_key["investment_to_revenue"]
    assert capex["method"] == "judgement"
    assert capex["sources"]
    assert capex["sources"][0]["page"]
    assert by_key["revenue_growth"]["method"] == "historical"
    assert all(d["sources"] for d in drivers)

    # A person overrides a driver: the value changes and the history keeps the reason.
    bad = await client.put(
        f"/plan-runs/{run_id}/drivers/revenue_growth",
        json={"value": "50", "reason": "percent instead of ratio"},
        headers=headers,
    )
    assert bad.status_code == 409
    changed = await client.put(
        f"/plan-runs/{run_id}/drivers/revenue_growth",
        json={"value": "0.5", "reason": "Senus 2030 target"},
        headers=headers,
    )
    growth = next(d for d in changed.json() if d["driver"] == "revenue_growth")
    assert growth["value"] == "0.500000"
    assert growth["method"] == "override"
    assert growth["baseline"].startswith("0.192")
    assert growth["overrides"][0]["reason"] == "Senus 2030 target"

    await _forecast(client, sessionmaker, headers, queue, run_id)
    await _scenarios(client, sessionmaker, headers, queue, run_id)
    await _report(client, sessionmaker, headers, queue, run_id)
    await _override_historicals(client, sessionmaker, headers, queue, run_id)


async def _forecast(
    client: httpx.AsyncClient,
    sessionmaker: async_sessionmaker[AsyncSession],
    headers: dict[str, str],
    queue: FakeQueue,
    run_id: str,
) -> None:
    """Approved drivers → 5-year forecast and budget → a person changes one year's input."""
    early = await client.post(
        f"/plan-runs/{run_id}/forecast/overrides",
        json={"input": "minimum_cash", "value": "50000", "reason": "buffer"},
        headers=headers,
    )
    assert early.status_code == 409  # the drivers are not approved yet
    approved = await client.post(f"/plan-runs/{run_id}/approve", json={}, headers=headers)
    assert approved.json()["current_stage"] == "forecast"
    commentary = Commentary(points=[CommentaryPoint(text="Revenue reaches {M1} in FY2026.")])
    await _run_queued(queue, sessionmaker, FakeLLM().queue(commentary))
    detail = (await client.get(f"/plan-runs/{run_id}", headers=headers)).json()
    forecast = _stage(detail, "forecast")
    assert forecast["status"] == "awaiting_review", forecast["error"]
    assert all(c["passed"] for c in forecast["checks"])
    payload = forecast["output"]["payload"]
    assert [c["label"] for c in payload["columns"]] == [
        "FY2026",
        "FY2027",
        "FY2028",
        "FY2029",
        "FY2030",
        "FY2031",
    ]
    assert len(payload["budget"]["months"]) == 12
    growth = next(i for i in payload["inputs"] if i["key"] == "revenue_growth")
    assert growth["values"][0]["value"].startswith("0.5")  # the overridden driver
    assert growth["driver_method"] == "override"
    assert payload["commentary"][0].startswith("Revenue reaches €")
    fy27 = payload["columns"][1]["values"]
    assert fy27["revenue"] == "1497003.00"

    bad_year = await client.post(
        f"/plan-runs/{run_id}/forecast/overrides",
        json={"input": "revenue_growth", "year": "FY2040", "value": "0.3", "reason": "later"},
        headers=headers,
    )
    assert bad_year.status_code == 409
    changed = await client.post(
        f"/plan-runs/{run_id}/forecast/overrides",
        json={"input": "revenue_growth", "year": "FY2028", "value": "0.3", "reason": "slower"},
        headers=headers,
    )
    assert changed.status_code == 202
    assert _stage(changed.json(), "forecast")["attempt"] == 2
    await _run_queued(queue, sessionmaker)  # no commentary queued: the forecast still stands
    detail = (await client.get(f"/plan-runs/{run_id}", headers=headers)).json()
    payload = _stage(detail, "forecast")["output"]["payload"]
    growth = next(i for i in payload["inputs"] if i["key"] == "revenue_growth")
    assert [v["origin"] for v in growth["values"]][:3] == ["driver", "override", "driver"]
    assert growth["values"][1]["override"]["reason"] == "slower"
    assert any(n.startswith("Commentary unavailable") for n in payload["notes"])

    # A failed or stale stage can be run again on request.
    rerun = await client.post(f"/plan-runs/{run_id}/stages/forecast/rerun", headers=headers)
    assert rerun.status_code == 202
    again = await client.post(f"/plan-runs/{run_id}/stages/forecast/rerun", headers=headers)
    assert again.status_code == 409  # already queued
    await _run_queued(queue, sessionmaker)


async def _scenarios(
    client: httpx.AsyncClient,
    sessionmaker: async_sessionmaker[AsyncSession],
    headers: dict[str, str],
    queue: FakeQueue,
    run_id: str,
) -> None:
    """Approved forecast → base, upside and downside → a person changes the downside's funding."""
    early = await client.post(
        f"/plan-runs/{run_id}/scenarios/overrides",
        json={
            "scenario": "downside",
            "input": "equity_funding_share",
            "value": "0",
            "reason": "early",
        },
        headers=headers,
    )
    assert early.status_code == 409  # the forecast is not approved yet
    approved = await client.post(f"/plan-runs/{run_id}/approve", json={}, headers=headers)
    assert approved.json()["current_stage"] == "scenarios"
    await _run_queued(queue, sessionmaker)
    detail = (await client.get(f"/plan-runs/{run_id}", headers=headers)).json()
    scenarios = _stage(detail, "scenarios")
    assert scenarios["status"] == "awaiting_review", scenarios["error"]
    assert [c["name"] for c in scenarios["checks"]] == [
        "base_statements_tie",
        "upside_statements_tie",
        "downside_statements_tie",
    ]
    assert all(c["passed"] for c in scenarios["checks"])
    cases = {s["name"]: s for s in scenarios["output"]["payload"]["scenarios"]}
    forecast = _stage(detail, "forecast")["output"]["payload"]
    # The base case is the approved forecast.
    assert cases["base"]["forecast"]["columns"] == forecast["columns"]
    peak = {name: float(c["summary"]["peak_funding"]) for name, c in cases.items()}
    assert peak["upside"] < peak["base"] < peak["downside"]

    base_case = await client.post(
        f"/plan-runs/{run_id}/scenarios/overrides",
        json={"scenario": "base", "input": "tax_rate", "value": "0.2", "reason": "base"},
        headers=headers,
    )
    assert base_case.status_code == 422  # the base case changes through the forecast
    changed = await client.post(
        f"/plan-runs/{run_id}/scenarios/overrides",
        json={
            "scenario": "downside",
            "input": "equity_funding_share",
            "value": "0",
            "reason": "bank facility",
        },
        headers=headers,
    )
    assert changed.status_code == 202
    assert _stage(changed.json(), "scenarios")["attempt"] == 2
    await _run_queued(queue, sessionmaker)
    detail = (await client.get(f"/plan-runs/{run_id}", headers=headers)).json()
    cases = {s["name"]: s for s in _stage(detail, "scenarios")["output"]["payload"]["scenarios"]}
    assert float(cases["downside"]["summary"]["peak_debt"]) > 0
    assert float(cases["downside"]["summary"]["equity_raised"]) == 0
    assert float(cases["base"]["summary"]["peak_debt"]) == 0

    # The model can be exported once the scenarios are approved, and not before.
    early = await client.get(f"/plan-runs/{run_id}/model/download", headers=headers)
    assert early.status_code == 409
    assert early.json()["detail"] == "Approve the scenarios before exporting the model"
    approved = await client.post(f"/plan-runs/{run_id}/approve", json={}, headers=headers)
    assert approved.json()["current_stage"] == "report"
    model = await _model(client, headers, run_id)
    assert {"Base", "Upside", "Downside"} <= set(model.sheetnames)
    reasons = [str(c.value) for c in model["Assumptions"]["I"] if c.value]
    assert any(r.startswith("bank facility (") for r in reasons)  # who and why, by name
    assert any("slower" in r for r in reasons)

    # Changing the base case re-runs the forecast and makes the scenarios stale.
    rebased = await client.post(
        f"/plan-runs/{run_id}/forecast/overrides",
        json={"input": "minimum_cash", "value": "100000", "reason": "covenant"},
        headers=headers,
    )
    assert rebased.status_code == 202
    assert _stage(rebased.json(), "scenarios")["status"] == "stale"
    pending = await client.get(f"/plan-runs/{run_id}/model/download", headers=headers)
    assert pending.status_code == 409  # never a model of figures that are being replaced
    await _run_queued(queue, sessionmaker)


async def _model(client: httpx.AsyncClient, headers: dict[str, str], run_id: str) -> Workbook:
    download = await client.get(f"/plan-runs/{run_id}/model/download", headers=headers)
    assert download.status_code == 200, download.text
    assert 'filename="senus-plc-financial-model-' in download.headers["content-disposition"]
    return load_workbook(BytesIO(download.content))


async def _report(
    client: httpx.AsyncClient,
    sessionmaker: async_sessionmaker[AsyncSession],
    headers: dict[str, str],
    queue: FakeQueue,
    run_id: str,
) -> None:
    """Approved scenarios → board deck → a person rewrites the headline → download → approve."""
    missing = await client.get(f"/plan-runs/{run_id}/report/download", headers=headers)
    assert missing.status_code == 409
    approved = await client.post(f"/plan-runs/{run_id}/approve", json={}, headers=headers)
    assert approved.json()["current_stage"] == "scenarios"
    await _run_queued(queue, sessionmaker)
    approved = await client.post(f"/plan-runs/{run_id}/approve", json={}, headers=headers)
    assert approved.json()["current_stage"] == "report"
    await _run_queued(queue, sessionmaker)  # no scripted narrative: the code writes it
    detail = (await client.get(f"/plan-runs/{run_id}", headers=headers)).json()
    report = _stage(detail, "report")
    assert report["status"] == "awaiting_review", report["error"]
    assert [c["name"] for c in report["checks"]] == [
        "deck_under_five_slides",
        "plan_checks_pass",
        "drivers_cited",
    ]
    payload = report["output"]["payload"]
    assert len(payload["deck"]["slides"]) == 4
    assert payload["deck"]["company"] == "Senus PLC"
    assert any(w.startswith("Narrative unavailable") for w in report["output"]["warnings"])
    sources = payload["deck"]["slides"][1]["table"]["rows"][0]["cells"][2]
    assert sources.startswith("Annual report FY2026, p. ")

    download = await client.get(f"/plan-runs/{run_id}/report/download", headers=headers)
    assert download.status_code == 200
    assert download.headers["content-type"].startswith("application/vnd.openxmlformats")
    assert 'filename="senus-plc-board-report-' in download.headers["content-disposition"]
    assert len(Presentation(BytesIO(download.content)).slides) == 4

    empty = await client.put(f"/plan-runs/{run_id}/report/narrative", json={}, headers=headers)
    assert empty.status_code == 422
    edited = await client.put(
        f"/plan-runs/{run_id}/report/narrative",
        json={"headline": "Raise before the summer.", "risks": ["Hiring slips."]},
        headers=headers,
    )
    assert edited.status_code == 200
    report = _stage(edited.json(), "report")
    assert report["attempt"] == 3  # the first went stale with the scenarios
    assert report["status"] == "awaiting_review"
    narrative = report["output"]["payload"]["narrative"]
    assert narrative["origins"]["headline"] == "edited"
    assert narrative["risks"] == ["Hiring slips."]
    assert narrative["summary"] == payload["narrative"]["summary"]
    assert (
        report["output"]["payload"]["deck"]["slides"][0]["takeaway"] == "Raise before the summer."
    )
    done = await client.post(f"/plan-runs/{run_id}/approve", json={}, headers=headers)
    assert done.json()["status"] == "approved"


async def _override_historicals(
    client: httpx.AsyncClient,
    sessionmaker: async_sessionmaker[AsyncSession],
    headers: dict[str, str],
    queue: FakeQueue,
    run_id: str,
) -> None:
    """Overriding a historical line re-runs the historicals and makes the drivers stale."""
    overridden = await client.post(
        f"/plan-runs/{run_id}/historicals/overrides",
        json={
            "line": "revenue",
            "period_end": "2026-06-30",
            "value": "1000000",
            "reason": "test",
        },
        headers=headers,
    )
    assert overridden.status_code == 202
    body = overridden.json()
    assert body["current_stage"] == "historicals"
    assert _stage(body, "historicals")["attempt"] == 2
    assert _stage(body, "assumptions")["status"] == "stale"
    assert _stage(body, "forecast")["status"] == "stale"
    await _run_queued(queue, sessionmaker)
    detail = (await client.get(f"/plan-runs/{run_id}", headers=headers)).json()
    rerun = _stage(detail, "historicals")
    assert rerun["status"] == "awaiting_review"
    assert not all(c["passed"] for c in rerun["checks"])  # gross profit no longer ties
    refused = await client.post(f"/plan-runs/{run_id}/approve", json={}, headers=headers)
    assert refused.status_code == 409
    forced = await client.post(
        f"/plan-runs/{run_id}/approve", json={"accept_failed_checks": True}, headers=headers
    )
    assert forced.status_code == 200


async def test_plan_runs_are_isolated_between_organisations(
    client: httpx.AsyncClient,
    sessionmaker: async_sessionmaker[AsyncSession],
    settings: Settings,
) -> None:
    alice, bob = await make_user(sessionmaker), await make_user(sessionmaker)
    company_id = await _company_with_facts(client, sessionmaker, auth(alice, settings), alice)
    run = await client.post(f"/companies/{company_id}/plan-runs", headers=auth(alice, settings))
    run_id = run.json()["id"]
    assert (
        await client.get(f"/plan-runs/{run_id}", headers=auth(bob, settings))
    ).status_code == 404
    approve = await client.post(
        f"/plan-runs/{run_id}/approve", json={}, headers=auth(bob, settings)
    )
    assert approve.status_code == 404


async def test_plans_and_documents_can_be_set_aside_and_restored(
    client: httpx.AsyncClient,
    sessionmaker: async_sessionmaker[AsyncSession],
    settings: Settings,
    queue: FakeQueue,
) -> None:
    user = await make_user(sessionmaker)
    headers = auth(user, settings)
    company_id = await _company_with_facts(client, sessionmaker, headers, user)
    run_id = (await client.post(f"/companies/{company_id}/plan-runs", headers=headers)).json()["id"]
    await _run_queued(queue, sessionmaker)  # a second plan can start once this one has

    archived = await client.put(
        f"/plan-runs/{run_id}/archived", json={"archived": True}, headers=headers
    )
    assert archived.status_code == 200
    assert archived.json()["archived_at"] is not None
    runs = (await client.get(f"/companies/{company_id}/plan-runs", headers=headers)).json()
    assert runs[0]["archived_at"] is not None  # still listed, marked, so it can be restored
    restored = await client.put(
        f"/plan-runs/{run_id}/archived", json={"archived": False}, headers=headers
    )
    assert restored.json()["archived_at"] is None

    # A document set aside is no longer read by plans.
    document = (await client.get(f"/companies/{company_id}/documents", headers=headers)).json()[0]
    aside = await client.put(
        f"/documents/{document['id']}/archived", json={"archived": True}, headers=headers
    )
    assert aside.json()["archived_at"] is not None
    assert (
        await client.post(f"/companies/{company_id}/plan-runs", headers=headers)
    ).status_code == 409
    await client.put(
        f"/documents/{document['id']}/archived", json={"archived": False}, headers=headers
    )
    assert (
        await client.post(f"/companies/{company_id}/plan-runs", headers=headers)
    ).status_code == 202
