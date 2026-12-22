"""The shared queue: turns between organisations, leases, and workers that stop or die."""

import asyncio
from collections.abc import Awaitable, Callable
from uuid import UUID, uuid4

import pytest
from sqlalchemy import func, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from assiduous_api.models import Company, Document, DocumentStatus, Job, JobKind, JobStatus
from assiduous_api.services import jobs
from assiduous_api.services.dispatcher import Dispatcher
from assiduous_api.services.jobs import Claim, LostClaimError, claim_next

from .conftest import make_user

pytestmark = pytest.mark.integration

Sessions = async_sessionmaker[AsyncSession]


async def _upload(sessionmaker: Sessions, count: int) -> tuple[UUID, list[UUID]]:
    """An organisation that has just uploaded ``count`` documents."""
    user = await make_user(sessionmaker)
    async with sessionmaker() as session:
        company = Company(
            organisation_id=user.organisation_id, name="C", currency="EUR", fiscal_year_end_month=6
        )
        session.add(company)
        await session.commit()
        ids = []
        for _ in range(count):
            document = Document(
                company_id=company.id,
                filename="d.pdf",
                content_type="application/pdf",
                size_bytes=1,
                sha256=uuid4().hex * 2,
                storage_key=uuid4().hex,
            )
            session.add(document)
            await session.flush()
            await jobs.submit(session, user.organisation_id, document_id=document.id)
            await session.commit()
            ids.append(document.id)
    return user.organisation_id, ids


async def _finish(sessionmaker: Sessions, claim: Claim) -> None:
    async with sessionmaker() as session, session.begin():
        await claim.finish(session)


async def _document(sessionmaker: Sessions, document_id: UUID) -> Document:
    async with sessionmaker() as session:
        document = await session.get(Document, document_id)
        assert document is not None
        return document


async def _wait_for(condition: Callable[[], Awaitable[bool]]) -> None:
    async with asyncio.timeout(10):
        while not await condition():  # noqa: ASYNC110 - it is in the database
            await asyncio.sleep(0.02)


async def test_one_worker_serves_organisations_by_turns(sessionmaker: Sessions) -> None:
    _, many = await _upload(sessionmaker, 5)
    _, few = await _upload(sessionmaker, 2)
    _, one = await _upload(sessionmaker, 1)

    async with sessionmaker() as session:
        ahead = await jobs.jobs_ahead(session)
    order = []
    while claim := await claim_next(sessionmaker):
        order.append(claim.target_id)
        await _finish(sessionmaker, claim)
    # First come, first served would have made the last person wait for all seven.
    assert order == [many[0], few[0], one[0], many[1], few[1], many[2], many[3], many[4]]
    # And what people were told is what happened.
    assert sorted(ahead, key=ahead.__getitem__) == order
    assert ahead[one[0]] == 2


async def test_a_busy_organisation_waits_but_uses_idle_workers(sessionmaker: Sessions) -> None:
    _, many = await _upload(sessionmaker, 4)
    first = [await claim_next(sessionmaker) for _ in range(2)]
    assert [c.target_id for c in first if c] == many[:2]  # nobody else is waiting: use both
    _, newcomer = await _upload(sessionmaker, 1)
    claim = await claim_next(sessionmaker)
    assert claim is not None
    assert claim.target_id == newcomer[0]


async def test_workers_claiming_at_once_never_share_a_job(sessionmaker: Sessions) -> None:
    for _ in range(3):
        await _upload(sessionmaker, 5)
    claims = await asyncio.gather(*(claim_next(sessionmaker) for _ in range(20)))
    taken = [c.target_id for c in claims if c]
    assert len(taken) == len(set(taken)) == 15


async def test_a_dead_workers_job_goes_back_and_its_late_result_is_refused(
    sessionmaker: Sessions,
) -> None:
    _, (document_id,) = await _upload(sessionmaker, 1)
    dead = await claim_next(sessionmaker, lease_s=0)
    assert dead is not None
    async with sessionmaker() as session, session.begin():
        await session.execute(update(Document).values(status=DocumentStatus.PROCESSING))
    assert await jobs.recover(sessionmaker) == 1
    assert (await _document(sessionmaker, document_id)).status is DocumentStatus.UPLOADED

    second = await claim_next(sessionmaker, lease_s=0)
    assert second is not None
    assert second.attempt == 2
    with pytest.raises(LostClaimError):
        await _finish(sessionmaker, dead)
    assert not await jobs.renew(sessionmaker, dead, lease_s=90)

    # A document that kills every worker is not tried for ever, and says why it stopped.
    assert await jobs.recover(sessionmaker) == 1
    document = await _document(sessionmaker, document_id)
    assert document.status is DocumentStatus.FAILED
    assert "out of memory" in (document.error or "")
    assert await claim_next(sessionmaker) is None


async def test_a_live_lease_is_left_alone(sessionmaker: Sessions) -> None:
    await _upload(sessionmaker, 1)
    claim = await claim_next(sessionmaker, lease_s=60)
    assert claim is not None
    assert await jobs.recover(sessionmaker) == 0
    await _finish(sessionmaker, claim)


async def test_dispatcher_respects_its_limits_and_empties_the_queue(sessionmaker: Sessions) -> None:
    await _upload(sessionmaker, 4)
    await _upload(sessionmaker, 3)
    running = peak = 0

    async def handler(_: Claim) -> None:
        nonlocal running, peak
        running += 1
        peak = max(peak, running)
        await asyncio.sleep(0.03)
        running -= 1

    dispatcher = Dispatcher(
        sessionmaker, {JobKind.DOCUMENT: handler}, max_jobs=4, max_documents=2, poll_s=0.05
    )
    dispatcher.start()

    async def empty() -> bool:
        async with sessionmaker() as session:
            left = await session.scalar(
                select(func.count()).select_from(Job).where(Job.status != JobStatus.DONE)
            )
        return left == 0

    await _wait_for(empty)
    await dispatcher.stop()
    assert peak == 2


async def test_stopping_drains_or_hands_back(sessionmaker: Sessions) -> None:
    _, (quick, slow) = await _upload(sessionmaker, 2)
    started: set[UUID] = set()

    async def handler(claim: Claim) -> None:
        started.add(claim.target_id)
        await asyncio.sleep(0.1 if claim.target_id == quick else 60)

    dispatcher = Dispatcher(
        sessionmaker, {JobKind.DOCUMENT: handler}, max_jobs=2, max_documents=2, poll_s=0.05
    )
    dispatcher.start()

    async def both() -> bool:
        return len(started) == 2

    await _wait_for(both)
    await dispatcher.stop(drain_s=0.5)
    async with sessionmaker() as session:
        rows = {j.document_id: j for j in await session.scalars(select(Job))}
    assert rows[quick].status is JobStatus.DONE
    assert rows[slow].status is JobStatus.WAITING
    assert rows[slow].attempts == 0  # a deploy does not count against the document


@pytest.mark.parametrize("failure", ["error", "timeout"])
async def test_a_failing_job_fails_its_document(sessionmaker: Sessions, failure: str) -> None:
    _, (document_id,) = await _upload(sessionmaker, 1)

    async def handler(_: Claim) -> None:
        if failure == "error":
            raise ValueError("boom")
        await asyncio.sleep(60)

    dispatcher = Dispatcher(
        sessionmaker,
        {JobKind.DOCUMENT: handler},
        max_jobs=1,
        max_documents=1,
        poll_s=0.05,
        timeout_s=0.1,
    )
    dispatcher.start()

    async def failed() -> bool:
        return (await _document(sessionmaker, document_id)).status is DocumentStatus.FAILED

    await _wait_for(failed)
    await dispatcher.stop()
    expected = "boom" if failure == "error" else "Stopped after"
    assert expected in ((await _document(sessionmaker, document_id)).error or "")


async def test_cancelled_work_stops_at_the_next_beat(sessionmaker: Sessions) -> None:
    await _upload(sessionmaker, 1)
    started, stopped = asyncio.Event(), asyncio.Event()

    async def handler(_: Claim) -> None:
        started.set()
        try:
            await asyncio.sleep(60)
        finally:
            stopped.set()

    dispatcher = Dispatcher(
        sessionmaker,
        {JobKind.DOCUMENT: handler},
        max_jobs=1,
        max_documents=1,
        poll_s=0.05,
        lease_s=0.6,
    )
    dispatcher.start()
    async with asyncio.timeout(10):
        await started.wait()
        async with sessionmaker() as session, session.begin():
            await session.execute(text("UPDATE jobs SET status = 'cancelled'"))
        await stopped.wait()
    await dispatcher.stop()
