"""Many people at once, against real API and worker processes. The model is simulated.

    createdb assiduous_load
    DATABASE_URL=postgresql+psycopg://assiduous:change-me@localhost:5432/assiduous_load \\
        uv run python -m tools.load_test --people 30 --api 1 --workers 1

Each person belongs to a different organisation. They upload a scanned page, start a plan,
follow it as the web app does, approve three stages and export the model to Excel. ``--hog N``
adds an organisation that uploads N documents just before anybody else. ``--kill`` kills a
worker in the middle (``SIGKILL``, as when it runs out of memory).
"""

import argparse
import asyncio
import json
import os
import signal
import statistics
import subprocess
import sys
import tempfile
import time
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit
from uuid import UUID, uuid4

import httpx
from redis.asyncio import Redis
from sqlalchemy import text

from agents.facts import records_from_report
from agents.ingestion.schemas import DocumentType
from assiduous_api.core.config import get_settings
from assiduous_api.core.security import create_access_token
from assiduous_api.db.session import get_engine, get_sessionmaker
from assiduous_api.models import (
    Company,
    Document,
    DocumentStatus,
    ExtractedFact,
    Organisation,
    User,
    UserRole,
)

ROOT = Path(__file__).parents[2]
REPORT = ROOT / "packages/agents/tests/fixtures/senus_annual_report_fy2026.json"
SCAN = ROOT / "packages/docproc/tests/fixtures/senus_ar_2026_pnl_scanned.pdf"
BUSY = {"uploaded", "processing", "pending", "running"}


@dataclass
class Results:
    latency: dict[str, list[float]] = field(default_factory=dict)
    statuses: Counter[int] = field(default_factory=Counter)
    journeys: list[float] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)


async def seed(name: str, *, with_plan_data: bool) -> tuple[str, dict[str, str]]:
    """An organisation, its user and a company that has already read an annual report."""
    async with get_sessionmaker()() as session:
        organisation = Organisation(name=name)
        session.add(organisation)
        await session.flush()
        user = User(
            organisation_id=organisation.id,
            email=f"{uuid4().hex}@load.test",
            full_name=name,
            role=UserRole.ADMIN,
            hashed_password="!",  # noqa: S106 - nobody logs in with it
        )
        company = Company(
            organisation_id=organisation.id, name=name, currency="EUR", fiscal_year_end_month=6
        )
        session.add_all([user, company])
        await session.flush()
        if with_plan_data:
            raw = json.loads(REPORT.read_text(encoding="utf-8"))
            document = Document(
                company_id=company.id,
                filename="senus-ar-fy2026.pdf",
                content_type="application/pdf",
                size_bytes=1,
                sha256=uuid4().hex * 2,
                storage_key=f"load/{uuid4().hex}",
                status=DocumentStatus.PROCESSED,
                page_count=31,
                document_type=DocumentType.ANNUAL_REPORT,
                classification=raw["classification"],
            )
            session.add(document)
            await session.flush()
            session.add_all(
                _fact(document.id, r) for r in records_from_report(raw, document_key="s")
            )
        await session.commit()
        token = create_access_token(user.id, get_settings())
        return str(company.id), {"Authorization": f"Bearer {token}"}


def _fact(document_id: UUID, record: Any) -> ExtractedFact:
    f = record.fact
    return ExtractedFact(
        document_id=document_id,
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


class Person:
    def __init__(self, base: str, company: str, headers: dict[str, str], out: Results) -> None:
        self.client = httpx.AsyncClient(base_url=f"{base}/api/v1", headers=headers, timeout=90)
        self.company = company
        self.out = out

    async def call(self, what: str, method: str, path: str, **kwargs: Any) -> httpx.Response:
        while True:
            started = time.monotonic()
            response = await self.client.request(method, path, **kwargs)
            self.out.latency.setdefault(what, []).append(time.monotonic() - started)
            self.out.statuses[response.status_code] += 1
            if response.status_code not in {429, 503}:
                return response
            await asyncio.sleep(int(response.headers.get("retry-after", "5")))

    async def upload(self) -> str:
        pdf = SCAN.read_bytes() + b"\n%" + uuid4().hex.encode()  # a different file each time
        files = {"file": ("scan.pdf", pdf, "application/pdf")}
        response = await self.call(
            "upload", "POST", f"/companies/{self.company}/documents", files=files
        )
        return str(response.json()["id"])

    async def until_read(self, count: int) -> list[dict[str, Any]]:
        while True:
            response = await self.call("list", "GET", f"/companies/{self.company}/documents")
            documents: list[dict[str, Any]] = response.json()
            if sum(d["status"] not in BUSY for d in documents) >= count:
                return documents
            await asyncio.sleep(2.5)

    async def journey(self) -> None:
        started = time.monotonic()
        await self.upload()
        failed = [d["error"] for d in await self.until_read(2) if d["status"] == "failed"]
        self.out.problems += failed
        run = (await self.call("start", "POST", f"/companies/{self.company}/plan-runs")).json()
        path = f"/plan-runs/{run['id']}"
        for _ in range(5):
            state = run
            while state["status"] in BUSY:
                await asyncio.sleep(2.5)
                state = (await self.call("state", "GET", f"{path}/state")).json()
            if state["status"] != "awaiting_review":
                self.out.problems.append(f"plan {state['status']} at {state['current_stage']}")
                return
            run = (await self.call("plan", "GET", path)).json()
            if run["current_stage"] == "report":  # the scenarios are approved
                break
            body = {"seen_version": run["version"], "accept_failed_checks": True}
            run = (await self.call("approve", "POST", f"{path}/approve", json=body)).json()
        excel = await self.call("excel", "GET", f"{path}/model/download")
        if excel.status_code != httpx.codes.OK:
            self.out.problems.append(f"excel: {excel.text[:200]}")
        self.out.journeys.append(time.monotonic() - started)


def percentile(values: list[float], share: float) -> float:
    return sorted(values)[min(int(len(values) * share), len(values) - 1)]


def peak_memory_mb(pid: int) -> float:
    try:
        status = Path(f"/proc/{pid}/status").read_text(encoding="ascii")
    except OSError:
        return 0
    line = next((x for x in status.splitlines() if x.startswith("VmHWM")), "VmHWM: 0 kB")
    return int(line.split()[1]) / 1024


async def report(out: Results, processes: dict[str, subprocess.Popen[bytes]], redis: Redis) -> None:
    print(f"\n{'request':<9}{'calls':>7}{'p50 ms':>9}{'p95 ms':>9}{'max ms':>9}")
    for what, seconds in sorted(out.latency.items()):
        p50, p95 = percentile(seconds, 0.5), percentile(seconds, 0.95)
        print(
            f"{what:<9}{len(seconds):>7}{p50 * 1000:>9.0f}{p95 * 1000:>9.0f}"
            f"{max(seconds) * 1000:>9.0f}"
        )
    print("answers:", dict(sorted(out.statuses.items())))
    if out.journeys:
        print(
            f"whole journeys: {len(out.journeys)}, median {statistics.median(out.journeys):.0f} s, "
            f"slowest {max(out.journeys):.0f} s"
        )
    async with get_engine().connect() as db:
        jobs = await db.execute(
            text(
                "SELECT kind::text, count(*), count(*) FILTER (WHERE attempts > 1), "
                "percentile_cont(0.5) WITHIN GROUP (ORDER BY waited), max(waited), "
                "count(*) FILTER (WHERE status <> 'done') FROM (SELECT *, "
                "extract(epoch FROM started_at - created_at) AS waited FROM jobs) j "
                "GROUP BY 1 ORDER BY 1"
            )
        )
        for kind, count, retried, median, longest, unfinished in jobs:
            print(
                f"{kind} jobs: {count}, waited {median:.1f} s (median) to {longest:.1f} s, "
                f"{retried} retried after a worker died, {unfinished} not finished"
            )
    sent = [score for _, score in await redis.zrange("loadtest:sent", 0, -1, withscores=True)]
    most = max((sum(t <= u < t + 60 for u in sent) for t in sent), default=0)
    print(f"model requests: {len(sent)}, at most {most} in any 60 s")
    for name, process in processes.items():
        print(f"{name}: peak memory {peak_memory_mb(process.pid):.0f} MB")
    print("problems:", out.problems or "none")


def start_processes(args: argparse.Namespace, storage: str) -> dict[str, subprocess.Popen[bytes]]:
    pin = ["taskset", "-c", args.cpus] if args.cpus else []
    env = {
        **os.environ,
        "STORAGE_DIR": storage,
        "GEMINI_RPM": str(args.rpm),
        "LOG_LEVEL": "WARNING",
        "SIM_LEASE_S": "9" if args.kill else "90",
    }
    commands = {
        f"api {i + 1}": f"uvicorn assiduous_api.main:create_app --factory --port {8100 + i}".split()
        for i in range(args.api)
    }
    for i in range(args.workers):
        commands[f"worker {i + 1}"] = ["arq", "tools.load_test.sim_worker.WorkerSettings"]
    with open(Path(storage) / "log", "wb") as log:
        return {
            name: subprocess.Popen([*pin, *command], env=env, stdout=log, stderr=log, cwd=ROOT)  # noqa: S603
            for name, command in commands.items()
        }


async def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    p.add_argument("--people", type=int, default=20)
    p.add_argument("--api", type=int, default=1, help="API processes")
    p.add_argument("--workers", type=int, default=1, help="worker processes")
    p.add_argument("--hog", type=int, default=0, metavar="N")
    p.add_argument("--kill", action="store_true")
    p.add_argument("--rpm", type=int, default=600, help="model requests per minute, all workers")
    p.add_argument("--cpus", help="pin API and workers to these cores, e.g. 0 (needs taskset)")
    args = p.parse_args()

    settings = get_settings()
    if not (urlsplit(str(settings.database_url)).path.endswith("_load")):
        p.error("use a database of its own, with a name ending in _load: it is emptied first")
    redis = Redis.from_url(str(settings.redis_url))
    await redis.delete("loadtest:sent", "llm:rpm:simulated")
    subprocess.run(["alembic", "upgrade", "head"], cwd=ROOT / "apps/api", check=True)  # noqa: S607, ASYNC221
    async with get_engine().begin() as db:
        await db.execute(text("TRUNCATE organisations CASCADE"))

    storage = tempfile.mkdtemp(prefix="load-test-")
    processes = start_processes(args, storage)
    try:
        bases = [f"http://127.0.0.1:{8100 + i}" for i in range(args.api)]
        await _wait_until_up(bases, processes)
        out = Results()
        people = [
            Person(bases[i % len(bases)], *await seed(f"Person {i}", with_plan_data=True), out)
            for i in range(args.people)
        ]
        started = time.monotonic()
        extra: list[asyncio.Task[Any]] = []
        if args.hog:
            hog = Person(bases[0], *await seed("Hog", with_plan_data=False), Results())
            for _ in range(args.hog):
                await hog.upload()
            print(f"one organisation queued {args.hog} documents first")
            extra.append(asyncio.create_task(hog.until_read(args.hog)))
        if args.kill:
            extra.append(asyncio.create_task(_kill_one(processes)))
        await asyncio.gather(*(person.journey() for person in people))
        print(f"everybody finished after {time.monotonic() - started:.0f} s")
        if extra:
            await asyncio.gather(*extra)
            print(f"and the rest after {time.monotonic() - started:.0f} s")
        await report(out, processes, redis)
        return 1 if out.problems or out.statuses.keys() - {200, 202, 429, 503} else 0
    finally:
        for process in processes.values():
            process.terminate()
        for process in processes.values():
            process.wait(timeout=30)
        await redis.aclose()
        await get_engine().dispose()
        print(f"process logs: {storage}/log")


async def _wait_until_up(bases: list[str], processes: dict[str, subprocess.Popen[bytes]]) -> None:
    async with httpx.AsyncClient() as client, asyncio.timeout(60):
        for base in bases:
            while True:
                try:
                    if (await client.get(f"{base}/api/v1/health/ready")).status_code == 200:  # noqa: PLR2004
                        break
                except httpx.TransportError:
                    pass
                await asyncio.sleep(0.2)
    await asyncio.sleep(2)  # the workers have no page to ask
    dead = [name for name, process in processes.items() if process.poll() is not None]
    if dead:
        msg = f"{', '.join(dead)} did not start: see the process log"
        raise RuntimeError(msg)


async def _kill_one(processes: dict[str, subprocess.Popen[bytes]]) -> None:
    """Kill the first worker while it holds a job."""
    async with asyncio.timeout(60):
        while True:
            async with get_engine().connect() as db:
                running = await db.scalar(
                    text("SELECT count(*) FROM jobs WHERE status = 'running'")
                )
            if running:
                break
            await asyncio.sleep(0.05)
    processes["worker 1"].send_signal(signal.SIGKILL)
    print("killed worker 1 while it was working")


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
