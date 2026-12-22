"""Runs queued jobs inside a worker process, a bounded number at a time.

arq hosts it: the process, its signals, the heartbeat behind ``arq --check`` and the wake-up
calls through Redis. Which job runs next is decided in :mod:`assiduous_api.services.jobs`.
"""

import asyncio
import contextlib
import time
from collections.abc import Awaitable, Callable, Mapping

import structlog
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from assiduous_api.models import JobKind
from assiduous_api.services import jobs
from assiduous_api.services.jobs import Claim, LostClaimError

log = structlog.get_logger()

Handler = Callable[[Claim], Awaitable[None]]


class Dispatcher:
    def __init__(
        self,
        sessionmaker: async_sessionmaker[AsyncSession],
        handlers: Mapping[JobKind, Handler],
        *,
        max_jobs: int,
        max_documents: int,
        poll_s: float = 5,
        lease_s: float = 90,
        timeout_s: float = 30 * 60,
    ) -> None:
        self._sessionmaker = sessionmaker
        self._handlers = handlers
        self._max_jobs = max_jobs
        self._max_documents = max_documents
        self._poll_s = poll_s
        self._lease_s = lease_s
        self._timeout_s = timeout_s
        self._bell = asyncio.Event()
        self._running: dict[asyncio.Task[None], JobKind] = {}
        self._loop: asyncio.Task[None] | None = None
        self._stopping = False
        self._next_recovery = 0.0

    def start(self) -> None:
        self._loop = asyncio.create_task(self._run())

    def wake(self) -> None:
        self._bell.set()

    async def stop(self, *, drain_s: float = 0) -> None:
        """Take no more work, give the running jobs ``drain_s`` to end, and hand back the rest
        for another worker to pick up."""
        if self._loop is not None:
            self._loop.cancel()
            await asyncio.gather(self._loop, return_exceptions=True)
        if self._running and drain_s > 0:
            log.info("dispatcher.draining", jobs=len(self._running), seconds=drain_s)
            await asyncio.wait(list(self._running), timeout=drain_s)
        self._stopping = True
        tasks = list(self._running)
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    def _free_kinds(self) -> list[JobKind]:
        """Documents take the memory, so they have a limit of their own; plan stages, which a
        person is usually waiting for, can use the slots documents may not."""
        if len(self._running) >= self._max_jobs:
            return []
        documents = sum(kind is JobKind.DOCUMENT for kind in self._running.values())
        return [k for k in JobKind if k is not JobKind.DOCUMENT or documents < self._max_documents]

    async def _run(self) -> None:
        while True:
            self._bell.clear()
            try:
                await self._recover()
                await self._fill()
            except Exception:  # e.g. the database restarting: try again at the next look
                log.exception("dispatcher.error")
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._bell.wait(), self._poll_s)

    async def _recover(self) -> None:
        if time.monotonic() >= self._next_recovery:
            await jobs.recover(self._sessionmaker)
            self._next_recovery = time.monotonic() + self._lease_s / 6

    async def _fill(self) -> None:
        while kinds := self._free_kinds():
            claim = await jobs.claim_next(self._sessionmaker, kinds=kinds, lease_s=self._lease_s)
            if claim is None:
                return
            task = asyncio.create_task(self._work(claim))
            self._running[task] = claim.kind
            task.add_done_callback(self._done)

    def _done(self, task: asyncio.Task[None]) -> None:
        del self._running[task]
        self._bell.set()  # a slot is free

    async def _work(self, claim: Claim) -> None:
        bound = log.bind(job_id=str(claim.job_id), kind=claim.kind.value, attempt=claim.attempt)
        bound.info("job.started")
        started = time.monotonic()
        work = asyncio.ensure_future(self._handlers[claim.kind](claim))
        beat = asyncio.create_task(self._keep(claim, work))
        try:
            await asyncio.wait_for(work, self._timeout_s)
            with contextlib.suppress(LostClaimError):  # usually closed with its result already
                async with self._sessionmaker() as session, session.begin():
                    await claim.finish(session)
            bound.info("job.finished", seconds=round(time.monotonic() - started, 1))
        except TimeoutError:
            await jobs.fail(
                self._sessionmaker, claim, f"Stopped after {self._timeout_s / 60:.0f} minutes"
            )
            bound.warning("job.timed_out")
        except asyncio.CancelledError:
            if not self._stopping:
                bound.info("job.cancelled")  # superseded, or another worker has it now
                return
            await jobs.release(self._sessionmaker, claim)
            bound.info("job.released")
        except LostClaimError:
            bound.info("job.cancelled")
        except Exception as exc:
            await jobs.fail(self._sessionmaker, claim, f"{type(exc).__name__}: {exc}"[:2000])
            bound.exception("job.failed")
        finally:
            beat.cancel()

    async def _keep(self, claim: Claim, work: asyncio.Future[None]) -> None:
        """Renew the lease while the work goes on; stop the work if the job is not ours."""
        while True:
            await asyncio.sleep(self._lease_s / 6)
            try:
                held = await jobs.renew(self._sessionmaker, claim, lease_s=self._lease_s)
            except Exception:
                log.exception("job.renew_failed", job_id=str(claim.job_id))
                continue
            if not held:
                work.cancel()
                return
