"""Several people using the app at the same moment."""

import asyncio
from pathlib import Path
from typing import Any

import httpx
import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agents.assumptions.schemas import DriverReview
from agents.testing import FakeLLM
from assiduous_api.core.config import Settings
from assiduous_api.models import AssumptionOverride, Job, JobStatus, StageRun
from assiduous_api.services.jobs import claim_next
from assiduous_api.services.planning import run_plan_stage

from .conftest import FIXTURES, FakeQueue, auth, make_user
from .test_plan_flow import COMPANY, CONFIG, _company_with_facts, _run_queued, _stage

pytestmark = pytest.mark.integration

NO_CHANGES = DriverReview(proposals=[], risks=[])
Sessions = async_sessionmaker[AsyncSession]


@pytest.fixture
async def plan(
    client: httpx.AsyncClient, sessionmaker: Sessions, settings: Settings, queue: FakeQueue
) -> tuple[str, dict[str, str]]:
    """A plan whose historicals wait for review, and its owner's headers."""
    user = await make_user(sessionmaker)
    headers = auth(user, settings)
    company_id = await _company_with_facts(client, sessionmaker, headers, user)
    run_id = (await client.post(f"/companies/{company_id}/plan-runs", headers=headers)).json()["id"]
    await _run_queued(queue, sessionmaker)
    return run_id, headers


async def _get(client: httpx.AsyncClient, run_id: str, headers: dict[str, str]) -> Any:
    return (await client.get(f"/plan-runs/{run_id}", headers=headers)).json()


async def test_only_one_of_several_approvals_counts(
    client: httpx.AsyncClient, sessionmaker: Sessions, plan: tuple[str, dict[str, str]]
) -> None:
    run_id, headers = plan
    seen = (await _get(client, run_id, headers))["version"]
    answers = await asyncio.gather(
        *(
            client.post(
                f"/plan-runs/{run_id}/approve", json={"seen_version": seen}, headers=headers
            )
            for _ in range(8)
        )
    )
    assert sorted(a.status_code for a in answers) == [200] + [409] * 7
    async with sessionmaker() as session:
        attempts = await session.scalar(
            select(func.count()).select_from(StageRun).where(StageRun.stage == "assumptions")
        )
        waiting = await session.scalar(
            select(func.count()).select_from(Job).where(Job.status == JobStatus.WAITING)
        )
    assert (attempts, waiting) == (1, 1)


async def test_nobody_approves_what_they_have_not_seen(
    client: httpx.AsyncClient,
    sessionmaker: Sessions,
    queue: FakeQueue,
    plan: tuple[str, dict[str, str]],
) -> None:
    run_id, headers = plan
    await client.post(f"/plan-runs/{run_id}/approve", json={}, headers=headers)
    await _run_queued(queue, sessionmaker, FakeLLM().queue(NO_CHANGES))
    seen = (await _get(client, run_id, headers))["version"]

    # Two people change a driver on the same version: the second is told, not overwritten.
    def change(value: str) -> Any:
        return client.put(
            f"/plan-runs/{run_id}/drivers/revenue_growth",
            json={"value": value, "reason": "my view", "seen_version": seen},
            headers=headers,
        )

    answers = await asyncio.gather(change("0.4"), change("0.6"))
    assert sorted(a.status_code for a in answers) == [200, 409]
    async with sessionmaker() as session:
        assert await session.scalar(select(func.count()).select_from(AssumptionOverride)) == 1

    # A third, still looking at the old drivers, cannot approve the new ones.
    stale = await client.post(
        f"/plan-runs/{run_id}/approve", json={"seen_version": seen}, headers=headers
    )
    assert stale.status_code == 409
    assert "while you had it open" in stale.json()["detail"]
    now = (await client.get(f"/plan-runs/{run_id}/state", headers=headers)).json()["version"]
    fresh = await client.post(
        f"/plan-runs/{run_id}/approve", json={"seen_version": now}, headers=headers
    )
    assert fresh.status_code == 200


@pytest.mark.parametrize("model_answers", [True, False])
async def test_a_result_made_obsolete_while_it_ran_is_not_shown_as_current(
    client: httpx.AsyncClient,
    sessionmaker: Sessions,
    plan: tuple[str, dict[str, str]],
    model_answers: bool,
) -> None:
    run_id, headers = plan
    await client.post(f"/plan-runs/{run_id}/approve", json={}, headers=headers)
    claim = await claim_next(sessionmaker)
    assert claim is not None

    class Meddler(FakeLLM):
        """While the model reviews the drivers, a colleague corrects last year's revenue."""

        async def parse(self, **kwargs: Any) -> Any:
            changed = await client.post(
                f"/plan-runs/{run_id}/historicals/overrides",
                json={
                    "line": "revenue",
                    "period_end": "2026-06-30",
                    "value": "900000",
                    "reason": "restated",
                },
                headers=headers,
            )
            assert changed.status_code == 202
            return await super().parse(**kwargs)

    llm = Meddler()
    if model_answers:
        llm.queue(NO_CHANGES)
    await run_plan_stage(
        claim.target_id,
        sessionmaker=sessionmaker,
        llm=llm,
        config=CONFIG,
        finish=claim.finish,
    )
    detail = await _get(client, run_id, headers)
    assert _stage(detail, "assumptions")["status"] == "stale"
    assert _stage(detail, "assumptions")["output"] is None
    assert _stage(detail, "historicals")["status"] == "pending"
    assert (detail["status"], detail["current_stage"]) == ("pending", "historicals")
    assert detail["jobs_ahead"] == 0


async def test_a_double_click_starts_one_plan(
    client: httpx.AsyncClient, sessionmaker: Sessions, settings: Settings
) -> None:
    user = await make_user(sessionmaker)
    headers = auth(user, settings)
    company_id = await _company_with_facts(client, sessionmaker, headers, user)
    answers = await asyncio.gather(
        *(client.post(f"/companies/{company_id}/plan-runs", headers=headers) for _ in range(4))
    )
    assert sorted(a.status_code for a in answers) == [202, 409, 409, 409]


async def test_the_same_file_uploaded_at_once_is_kept_once(
    client: httpx.AsyncClient, sessionmaker: Sessions, settings: Settings, tmp_path: Path
) -> None:
    headers = auth(await make_user(sessionmaker), settings)
    company_id = (await client.post("/companies", json=COMPANY, headers=headers)).json()["id"]
    pdf = (FIXTURES / "senus_agm_2026.pdf").read_bytes()
    answers = await asyncio.gather(
        *(
            client.post(
                f"/companies/{company_id}/documents",
                files={"file": ("agm.pdf", pdf, "application/pdf")},
                headers=headers,
            )
            for _ in range(5)
        )
    )
    assert sorted(a.status_code for a in answers) == [202] + [409] * 4
    assert len(list((tmp_path / "documents").iterdir())) == 1


async def test_waiting_documents_say_how_many_go_first_and_have_a_limit(
    client: httpx.AsyncClient, sessionmaker: Sessions, settings: Settings
) -> None:
    settings.max_waiting_jobs_per_organisation = 1
    pdf = (FIXTURES / "senus_agm_2026.pdf").read_bytes()
    companies = []
    for _ in range(2):
        headers = auth(await make_user(sessionmaker), settings)
        company_id = (await client.post("/companies", json=COMPANY, headers=headers)).json()["id"]
        first = await client.post(
            f"/companies/{company_id}/documents",
            files={"file": ("a.pdf", pdf, "application/pdf")},
            headers=headers,
        )
        assert first.status_code == 202
        companies.append((company_id, headers))
    ahead = [
        (await client.get(f"/companies/{c}/documents", headers=h)).json()[0]["jobs_ahead"]
        for c, h in companies
    ]
    assert ahead == [0, 1]
    company_id, headers = companies[1]
    refused = await client.post(
        f"/companies/{company_id}/documents",
        files={"file": ("b.pdf", pdf + b"\n", "application/pdf")},
        headers=headers,
    )
    assert refused.status_code == 429
    assert refused.headers["retry-after"]
