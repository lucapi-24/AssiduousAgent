"""Plan run end to end: historicals → approval → drivers → overrides, on the Senus extraction."""

import json
from pathlib import Path
from typing import Any
from uuid import UUID

import httpx
import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agents.assumptions import AssumptionsConfig
from agents.assumptions.schemas import DriverProposal, DriverReview, RiskNote
from agents.facts import records_from_report
from agents.ingestion.schemas import DocumentType
from agents.testing import FakeLLM
from assiduous_api.core.config import Settings
from assiduous_api.models import Document, DocumentStatus, ExtractedFact, User
from assiduous_api.services.planning import STAGE_JOB, run_plan_stage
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
    function, args, _ = queue.jobs.pop()
    assert function == STAGE_JOB
    await run_plan_stage(
        UUID(args[0]), sessionmaker=sessionmaker, llm=llm or FakeLLM(), config=CONFIG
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

    await _override_historicals(client, sessionmaker, headers, queue, run_id)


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
