"""The shared queue: who goes next, who holds what, and what happens when a worker dies.

**Turns, not first come first served.** Jobs are ranked by how much their organisation already
has running plus its own place in line, then by who was served longest ago. One organisation
uploading twenty documents therefore gets one turn per round, like everybody else, and still
uses every worker when nobody else is waiting.

**Leases.** A worker owns a job while it keeps renewing the lease. If it is killed (out of
memory, a deploy, a lost machine) the lease runs out and the job goes back to the queue, up to
``MAX_ATTEMPTS`` times, so a document that kills the worker cannot do it forever.

Lock order everywhere: plan run, then job.
"""

from collections.abc import Collection, Iterable, Sequence
from dataclasses import dataclass, field
from typing import Any
from uuid import UUID, uuid4

import structlog
from redis.exceptions import RedisError
from sqlalchemy import func, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from assiduous_api.models import (
    Document,
    DocumentStatus,
    Job,
    JobKind,
    JobStatus,
    PlanRun,
    RunStatus,
    StageRun,
)
from assiduous_api.services.ports import JobQueue

log = structlog.get_logger()

WAKE_JOB = "wake"
MAX_ATTEMPTS = 2
_CLAIM_LOCK = 0x6A6F6273  # advisory lock key ("jobs"): one claim at a time, for exact turns
_ALL_KINDS = tuple(JobKind)

# The order in which waiting jobs will be served. Used both to pick the next one and to tell
# people how many go before theirs, so the two cannot disagree.
_IN_ORDER = """
    WITH busy AS (
        SELECT organisation_id, count(*) AS running
        FROM jobs WHERE status = 'running' GROUP BY organisation_id
    ), waiting AS (
        SELECT id, organisation_id, created_at, document_id, stage_run_id,
               row_number() OVER (
                   PARTITION BY organisation_id ORDER BY (kind = 'stage') DESC, created_at, id
               ) AS turn
        FROM jobs WHERE status = 'waiting' AND kind::text = ANY(:kinds)
    ), served AS (
        SELECT o.organisation_id,
               (SELECT max(started_at) FROM jobs j WHERE j.organisation_id = o.organisation_id)
                   AS last_at
        FROM (SELECT DISTINCT organisation_id FROM waiting) o
    )
    SELECT w.id, w.document_id, w.stage_run_id,
           row_number() OVER (
               ORDER BY coalesce(b.running, 0) + w.turn, s.last_at NULLS FIRST, w.created_at, w.id
           ) AS position
    FROM waiting w
    JOIN served s USING (organisation_id)
    LEFT JOIN busy b USING (organisation_id)
    ORDER BY position
"""


class QueueFullError(Exception):
    """The organisation already has as many jobs waiting as it may have."""


class LostClaimError(Exception):
    """The job was cancelled, or given to another worker because the lease ran out."""


# --- Asking for work ---------------------------------------------------------------------------


async def submit(
    session: AsyncSession,
    organisation_id: UUID,
    *,
    document_id: UUID | None = None,
    stage_run_id: UUID | None = None,
    options: dict[str, Any] | None = None,
) -> Job:
    """Queue work in the caller's transaction. Ring the bell with :func:`ring` after commit."""
    job = Job(
        organisation_id=organisation_id,
        kind=JobKind.DOCUMENT if document_id is not None else JobKind.STAGE,
        document_id=document_id,
        stage_run_id=stage_run_id,
        options=options or {},
    )
    session.add(job)
    await session.flush()
    return job


async def check_room(session: AsyncSession, organisation_id: UUID, limit: int) -> None:
    """Refuse new documents beyond ``limit`` waiting ones, before any work is done for them."""
    waiting = await session.scalar(
        select(func.count())
        .select_from(Job)
        .where(Job.organisation_id == organisation_id, Job.status == JobStatus.WAITING)
    )
    if (waiting or 0) >= limit:
        msg = f"You already have {waiting} jobs waiting. Try again when some have finished"
        raise QueueFullError(msg)


async def ring(queue: JobQueue) -> None:
    """Tell a worker to look at the queue now. Only speed depends on it: the job is already
    saved and workers look by themselves every few seconds."""
    try:
        await queue.enqueue_job(WAKE_JOB)
    except (RedisError, OSError) as exc:
        log.warning("jobs.bell_failed", error=str(exc))


async def cancel_stage_jobs(session: AsyncSession, stage_run_ids: Collection[UUID]) -> None:
    """Drop work whose result nobody will use. A worker already on it stops at its next beat."""
    if not stage_run_ids:
        return
    await session.execute(
        update(Job)
        .where(
            Job.stage_run_id.in_(stage_run_ids),
            Job.status.in_([JobStatus.WAITING, JobStatus.RUNNING]),
        )
        .values(status=JobStatus.CANCELLED, finished_at=func.now())
    )


async def jobs_ahead(session: AsyncSession) -> dict[UUID, int]:
    """How many jobs go before each waiting one, by document or stage run id."""
    rows = await session.execute(text(_IN_ORDER), {"kinds": _kinds(_ALL_KINDS)})
    return {r.document_id or r.stage_run_id: r.position - 1 for r in rows}


def _kinds(kinds: Iterable[JobKind]) -> list[str]:
    return [k.value for k in kinds]


# --- Doing the work ----------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Claim:
    """A job this worker holds."""

    job_id: UUID
    kind: JobKind
    target_id: UUID
    token: UUID
    attempt: int
    options: dict[str, Any] = field(default_factory=dict)

    async def finish(self, session: AsyncSession, status: JobStatus = JobStatus.DONE) -> None:
        """Close the job in the transaction that saves its result: both happen or neither.

        Raises LostClaimError if this worker no longer holds it, so a worker that was frozen
        while another one took over cannot write its late result.
        """
        closed = await session.scalar(
            update(Job)
            .where(
                Job.id == self.job_id,
                Job.claim_token == self.token,
                Job.status == JobStatus.RUNNING,
            )
            .values(status=status, finished_at=func.now(), lease_expires_at=None)
            .returning(Job.id)
        )
        if closed is None:
            msg = f"Job {self.job_id} is no longer held by this worker"
            raise LostClaimError(msg)


async def claim_next(
    sessionmaker: async_sessionmaker[AsyncSession],
    *,
    kinds: Sequence[JobKind] = _ALL_KINDS,
    lease_s: float = 90,
) -> Claim | None:
    """Take the next job by turns, or None when nothing of these kinds is waiting."""
    async with sessionmaker() as session, session.begin():
        await session.execute(select(func.pg_advisory_xact_lock(_CLAIM_LOCK)))
        for row in (await session.execute(text(_IN_ORDER), {"kinds": _kinds(kinds)})).all():
            token = uuid4()
            job = await session.scalar(
                update(Job)
                # Checked again: it may have been cancelled since the list was read.
                .where(Job.id == row.id, Job.status == JobStatus.WAITING)
                .values(
                    status=JobStatus.RUNNING,
                    claim_token=token,
                    attempts=Job.attempts + 1,
                    started_at=func.clock_timestamp(),
                    lease_expires_at=func.clock_timestamp()
                    + func.make_interval(0, 0, 0, 0, 0, 0, lease_s),
                )
                .returning(Job)
            )
            if job is not None:
                return Claim(
                    job_id=job.id,
                    kind=job.kind,
                    target_id=row.document_id or row.stage_run_id,
                    token=token,
                    attempt=job.attempts,
                    options=job.options,
                )
    return None


async def renew(
    sessionmaker: async_sessionmaker[AsyncSession], claim: Claim, *, lease_s: float
) -> bool:
    """Keep holding the job. False when it was cancelled or given to somebody else."""
    async with sessionmaker() as session, session.begin():
        renewed = await session.scalar(
            update(Job)
            .where(
                Job.id == claim.job_id,
                Job.claim_token == claim.token,
                Job.status == JobStatus.RUNNING,
            )
            .values(
                lease_expires_at=func.clock_timestamp()
                + func.make_interval(0, 0, 0, 0, 0, 0, lease_s)
            )
            .returning(Job.id)
        )
    return renewed is not None


async def _give_back(
    session: AsyncSession, job_id: UUID, token: UUID | None, *, error: str | None, count: bool
) -> bool:
    """Return a running job to the queue, or fail it for good with ``error``.

    The document or stage goes with it, so nothing is left "processing" with nobody on it.
    """
    stage_run_id = await session.scalar(select(Job.stage_run_id).where(Job.id == job_id))
    run: PlanRun | None = None
    if stage_run_id is not None:
        run = await session.scalar(
            select(PlanRun)
            .where(
                PlanRun.id
                == select(StageRun.plan_run_id).where(StageRun.id == stage_run_id).scalar_subquery()
            )
            .with_for_update()
        )
    job = await session.scalar(
        select(Job)
        .where(Job.id == job_id, Job.claim_token == token, Job.status == JobStatus.RUNNING)
        .with_for_update()
    )
    if job is None:
        return False
    failed = error is not None
    job.status = JobStatus.FAILED if failed else JobStatus.WAITING
    job.finished_at = func.now() if failed else None
    job.claim_token = job.lease_expires_at = None
    if not count:
        job.attempts -= 1
    if job.document_id is not None:
        document = await session.get(Document, job.document_id)
        if document is not None and document.status in {
            DocumentStatus.UPLOADED,
            DocumentStatus.PROCESSING,
        }:
            document.status = DocumentStatus.FAILED if failed else DocumentStatus.UPLOADED
            document.error = error
        return True
    stage_run = await session.get(StageRun, stage_run_id)
    if (
        run is not None
        and stage_run is not None
        and stage_run.status in {RunStatus.PENDING, RunStatus.RUNNING}
    ):
        stage_run.status = run.status = RunStatus.FAILED if failed else RunStatus.PENDING
        stage_run.error = error
        run.version += 1
    return True


async def release(sessionmaker: async_sessionmaker[AsyncSession], claim: Claim) -> None:
    """Hand the job back untouched because this worker is shutting down (e.g. a deploy)."""
    async with sessionmaker() as session, session.begin():
        await _give_back(session, claim.job_id, claim.token, error=None, count=False)


async def fail(sessionmaker: async_sessionmaker[AsyncSession], claim: Claim, error: str) -> None:
    async with sessionmaker() as session, session.begin():
        await _give_back(session, claim.job_id, claim.token, error=error, count=True)


async def recover(sessionmaker: async_sessionmaker[AsyncSession]) -> int:
    """Take back the jobs of workers that stopped renewing their lease."""
    async with sessionmaker() as session:
        expired = (
            await session.execute(
                select(Job.id, Job.claim_token, Job.attempts).where(
                    Job.status == JobStatus.RUNNING, Job.lease_expires_at < func.now()
                )
            )
        ).all()
    recovered = 0
    for job_id, token, attempts in expired:
        error = (
            f"The worker stopped {attempts} times while working on this, probably because it ran "
            "out of memory. You can try again."
            if attempts >= MAX_ATTEMPTS
            else None
        )
        async with sessionmaker() as session, session.begin():
            if await _give_back(session, job_id, token, error=error, count=True):
                recovered += 1
                log.warning(
                    "jobs.recovered", job_id=str(job_id), attempts=attempts, gave_up=bool(error)
                )
    return recovered
