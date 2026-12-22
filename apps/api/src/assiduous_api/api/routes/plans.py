"""Plan runs: start the pipeline, follow each stage, approve it or override its output."""

import asyncio
import re
from collections import defaultdict
from datetime import UTC, date, datetime
from typing import Annotated, cast
from uuid import UUID

import structlog
from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from pydantic import BaseModel
from sqlalchemy import select

from agents import PIPELINE, StageName
from agents.report import Deck, render
from agents.report.stage import Section
from agents.workbook import WorkbookError
from agents.workbook import build as build_workbook
from assiduous_api.api.deps import (
    CompanyDep,
    CurrentUser,
    EditorUser,
    HeavyGate,
    QueueDep,
    SessionDep,
)
from assiduous_api.api.schemas import (
    ApproveRequest,
    DriverOut,
    DriverOverrideIn,
    DriverOverrideOut,
    EventOut,
    ForecastOverrideIn,
    HistoricalOverrideIn,
    PlanChange,
    PlanRunDetail,
    PlanRunOut,
    ReportNarrativeIn,
    ScenarioOverrideIn,
    SourceOut,
    StageRunOut,
    TargetOut,
)
from assiduous_api.models import (
    AgentEvent,
    Assumption,
    AssumptionOverride,
    AssumptionSource,
    Company,
    PlanRun,
    RunStatus,
    StageRun,
)
from assiduous_api.services import jobs, planning
from fin_engine import DRIVER_SPECS, DriverKey

router = APIRouter(tags=["plans"])
log = structlog.get_logger()


async def get_plan_run(plan_run_id: UUID, user: CurrentUser, session: SessionDep) -> PlanRun:
    run = await session.scalar(
        select(PlanRun)
        .join(Company)
        .where(PlanRun.id == plan_run_id, Company.organisation_id == user.organisation_id)
    )
    if run is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Plan run not found")
    return run


PlanRunDep = Annotated[PlanRun, Depends(get_plan_run)]


def _conflict(exc: planning.PlanError) -> HTTPException:
    return HTTPException(status.HTTP_409_CONFLICT, str(exc))


async def _detail(session: SessionDep, run: PlanRun) -> PlanRunDetail:
    latest = await planning.latest_attempts(session, run.id)
    stages = [StageRunOut.model_validate(latest[s]) for s in PIPELINE if s in latest]
    return PlanRunDetail(**(await _summary(session, run)).model_dump(), stages=stages)


async def _summary(session: SessionDep, run: PlanRun) -> PlanRunOut:
    out = PlanRunOut.model_validate(run)
    if run.status is RunStatus.PENDING:
        waiting = await session.scalar(
            select(StageRun.id).where(
                StageRun.plan_run_id == run.id, StageRun.status == RunStatus.PENDING
            )
        )
        if waiting is not None:
            out.jobs_ahead = (await jobs.jobs_ahead(session)).get(waiting)
    return out


@router.post(
    "/companies/{company_id}/plan-runs",
    status_code=status.HTTP_202_ACCEPTED,
    responses={409: {"description": "No processed documents"}},
)
async def start_plan_run(
    company: CompanyDep, user: EditorUser, session: SessionDep, queue: QueueDep
) -> PlanRunDetail:
    """Start a plan from the company's processed documents (runs the historicals stage)."""
    try:
        stage_run = await planning.start_run(session, company, user)
    except planning.PlanError as exc:
        raise _conflict(exc) from exc
    await session.commit()
    await jobs.ring(queue)
    run = await session.get(PlanRun, stage_run.plan_run_id)
    assert run is not None  # noqa: S101 - just created
    return await _detail(session, run)


@router.get("/companies/{company_id}/plan-runs")
async def list_plan_runs(company: CompanyDep, session: SessionDep) -> list[PlanRunOut]:
    rows = await session.scalars(
        select(PlanRun).where(PlanRun.company_id == company.id).order_by(PlanRun.created_at.desc())
    )
    return [PlanRunOut.model_validate(r) for r in rows]


class ArchiveRequest(BaseModel):
    archived: bool


@router.put("/plan-runs/{plan_run_id}/archived")
async def archive_plan_run(
    run: PlanRunDep, body: ArchiveRequest, _user: EditorUser, session: SessionDep
) -> PlanRunOut:
    """Hide a plan from the company's plans (or restore it). Nothing in it is deleted."""
    await planning.begin_change(session, run, None)
    if body.archived and run.archived_at is None:
        run.archived_at = datetime.now(UTC)
    elif not body.archived:
        run.archived_at = None
    await session.commit()
    return PlanRunOut.model_validate(run)


@router.get("/plan-runs/{plan_run_id}")
async def plan_run_detail(run: PlanRunDep, session: SessionDep) -> PlanRunDetail:
    """The run and the latest attempt of each stage, with its output, checks and warnings."""
    return await _detail(session, run)


@router.get("/plan-runs/{plan_run_id}/state")
async def plan_run_state(run: PlanRunDep, session: SessionDep) -> PlanRunOut:
    """The run without its stages: a few hundred bytes to poll. Load the rest when ``version``
    changes."""
    return await _summary(session, run)


@router.get("/plan-runs/{plan_run_id}/stages/{stage}/events")
async def stage_events(
    run: PlanRunDep,
    stage: StageName,
    session: SessionDep,
    after: Annotated[int, Query(ge=0, description="Return events with a larger id")] = 0,
) -> list[EventOut]:
    """What the agents did in every attempt of a stage; poll with ``after`` to follow live."""
    rows = await session.scalars(
        select(AgentEvent)
        .join(StageRun)
        .where(StageRun.plan_run_id == run.id, StageRun.stage == stage, AgentEvent.id > after)
        .order_by(AgentEvent.id)
        .limit(500)
    )
    return [EventOut.model_validate(e) for e in rows]


@router.post("/plan-runs/{plan_run_id}/approve", responses={409: {"description": "Not ready"}})
async def approve_stage(
    run: PlanRunDep, body: ApproveRequest, user: EditorUser, session: SessionDep, queue: QueueDep
) -> PlanRunDetail:
    """Approve the stage under review; the next stage starts in the background."""
    try:
        following = await planning.approve(
            session,
            run,
            user,
            accept_failed_checks=body.accept_failed_checks,
            seen_version=body.seen_version,
        )
    except planning.PlanError as exc:
        raise _conflict(exc) from exc
    await session.commit()
    if following is not None:
        await jobs.ring(queue)
    return await _detail(session, run)


@router.post("/plan-runs/{plan_run_id}/historicals/overrides", status_code=status.HTTP_202_ACCEPTED)
async def override_historical(
    run: PlanRunDep,
    body: HistoricalOverrideIn,
    user: EditorUser,
    session: SessionDep,
    queue: QueueDep,
) -> PlanRunDetail:
    """Set one line of one year; the historicals are rebuilt and later stages become stale."""
    try:
        await planning.override_historical(
            session,
            run,
            user,
            line=body.line,
            period_end=body.period_end,
            value=body.value,
            reason=body.reason,
            seen_version=body.seen_version,
        )
    except planning.PlanError as exc:
        raise _conflict(exc) from exc
    await session.commit()
    await jobs.ring(queue)
    return await _detail(session, run)


@router.post(
    "/plan-runs/{plan_run_id}/stages/{stage}/rerun",
    status_code=status.HTTP_202_ACCEPTED,
    responses={409: {"description": "Running, or the previous stage is not approved"}},
)
async def rerun_stage(  # noqa: PLR0917 - FastAPI dependencies
    run: PlanRunDep,
    stage: StageName,
    user: EditorUser,
    session: SessionDep,
    queue: QueueDep,
    body: PlanChange | None = None,
) -> PlanRunDetail:
    """Run a stage again (it failed, went stale after an override, or to retry the model)."""
    try:
        await planning.rerun(session, run, stage, seen_version=body.seen_version if body else None)
    except planning.PlanError as exc:
        raise _conflict(exc) from exc
    await session.commit()
    await jobs.ring(queue)
    return await _detail(session, run)


@router.post(
    "/plan-runs/{plan_run_id}/forecast/overrides",
    status_code=status.HTTP_202_ACCEPTED,
    responses={409: {"description": "Drivers not approved, value out of range or unknown year"}},
)
async def override_forecast(
    run: PlanRunDep,
    body: ForecastOverrideIn,
    user: EditorUser,
    session: SessionDep,
    queue: QueueDep,
) -> PlanRunDetail:
    """Set a forecast input for one year or every year; the forecast is rebuilt with it."""
    try:
        await planning.override_forecast(
            session,
            run,
            user,
            key=body.input,
            year=body.year,
            value=body.value,
            reason=body.reason,
            seen_version=body.seen_version,
        )
    except planning.PlanError as exc:
        raise _conflict(exc) from exc
    await session.commit()
    await jobs.ring(queue)
    return await _detail(session, run)


@router.post(
    "/plan-runs/{plan_run_id}/scenarios/overrides",
    status_code=status.HTTP_202_ACCEPTED,
    responses={409: {"description": "Forecast not approved, value out of range or unknown year"}},
)
async def override_scenario(
    run: PlanRunDep,
    body: ScenarioOverrideIn,
    user: EditorUser,
    session: SessionDep,
    queue: QueueDep,
) -> PlanRunDetail:
    """Set an input of the upside or downside case; the scenarios are rebuilt with it."""
    try:
        await planning.override_forecast(
            session,
            run,
            user,
            key=body.input,
            year=body.year,
            value=body.value,
            reason=body.reason,
            scenario=body.scenario,
            seen_version=body.seen_version,
        )
    except planning.PlanError as exc:
        raise _conflict(exc) from exc
    await session.commit()
    await jobs.ring(queue)
    return await _detail(session, run)


async def _drivers(session: SessionDep, run: PlanRun) -> list[DriverOut]:
    stage_run = (await planning.latest_attempts(session, run.id)).get(StageName.ASSUMPTIONS)
    if stage_run is None:
        return []
    assumptions = list(
        await session.scalars(select(Assumption).where(Assumption.stage_run_id == stage_run.id))
    )
    ids = [a.id for a in assumptions]
    sources: dict[UUID, list[AssumptionSource]] = defaultdict(list)
    for s in await session.scalars(
        select(AssumptionSource).where(AssumptionSource.assumption_id.in_(ids))
    ):
        sources[s.assumption_id].append(s)
    overrides: dict[UUID, list[AssumptionOverride]] = defaultdict(list)
    for o in await session.scalars(
        select(AssumptionOverride)
        .where(AssumptionOverride.assumption_id.in_(ids))
        .order_by(AssumptionOverride.created_at)
    ):
        overrides[o.assumption_id].append(o)
    order = {k: i for i, k in enumerate(DriverKey)}
    out = []
    for a in sorted(assumptions, key=lambda a: order[DriverKey(a.driver)]):
        key = DriverKey(a.driver)
        out.append(
            DriverOut(
                driver=key,
                description=DRIVER_SPECS[key].description,
                value=a.value,
                unit=a.unit,
                method=a.method,
                baseline=a.baseline,
                target=None
                if a.target_value is None or a.target_year is None
                else TargetOut(
                    value=a.target_value,
                    year=f"FY{a.target_year}",
                    rationale=a.target_rationale or "",
                ),
                rationale=a.rationale,
                sources=[SourceOut.model_validate(s) for s in sources[a.id]],
                overrides=[DriverOverrideOut.model_validate(o) for o in overrides[a.id]],
            )
        )
    return out


@router.get("/plan-runs/{plan_run_id}/drivers")
async def list_drivers(run: PlanRunDep, session: SessionDep) -> list[DriverOut]:
    """Current driver values (overrides applied) with their citations and change history."""
    return await _drivers(session, run)


@router.put(
    "/plan-runs/{plan_run_id}/drivers/{driver}",
    responses={409: {"description": "Stage not finished or value out of range"}},
)
async def override_driver(
    run: PlanRunDep,
    driver: DriverKey,
    body: DriverOverrideIn,
    user: EditorUser,
    session: SessionDep,
) -> list[DriverOut]:
    try:
        await planning.override_driver(
            session,
            run,
            user,
            key=driver,
            value=body.value,
            reason=body.reason,
            seen_version=body.seen_version,
        )
    except planning.PlanError as exc:
        raise _conflict(exc) from exc
    await session.commit()
    return await _drivers(session, run)


PPTX = "application/vnd.openxmlformats-officedocument.presentationml.presentation"


XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def _attachment(content: bytes, media_type: str, company: str, what: str, day: date) -> Response:
    """A download named after the company, the document and the day it was prepared."""
    slug = re.sub(r"[^A-Za-z0-9]+", "-", company).strip("-").lower() or "company"
    suffix = "pptx" if media_type == PPTX else "xlsx"
    name = f"{slug}-{what}-{day.isoformat()}.{suffix}"
    return Response(
        content=content,
        media_type=media_type,
        headers={
            "Content-Disposition": f'attachment; filename="{name}"',
            "Cache-Control": "no-store",
        },
    )


@router.get(
    "/plan-runs/{plan_run_id}/model/download",
    response_class=Response,
    responses={
        200: {"content": {XLSX: {}}, "description": "The financial model"},
        409: {"description": "The forecast has not been built, or it must run again"},
    },
)
async def download_model(run: PlanRunDep, session: SessionDep, gate: HeavyGate) -> Response:
    """The model as an Excel workbook with live formulas: every case, or the base case alone
    until the scenarios have run."""
    try:
        source = await planning.model_source(session, run)
        await session.commit()  # frees the connection while the file is built
        async with gate.enter():
            content = await asyncio.to_thread(build_workbook, source)
    except planning.PlanError as exc:
        raise _conflict(exc) from exc
    except WorkbookError as exc:
        log.warning("model_export_mismatch", plan_run_id=str(run.id), error=str(exc))
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "This plan was computed by an earlier version of the model. Run the forecast again, "
            "then export it",
        ) from exc
    return _attachment(content, XLSX, source.company, "financial-model", source.prepared_on)


@router.get(
    "/plan-runs/{plan_run_id}/report/download",
    response_class=Response,
    responses={
        200: {"content": {PPTX: {}}, "description": "The board deck"},
        409: {"description": "The report has not been built"},
    },
)
async def download_report(run: PlanRunDep, session: SessionDep, gate: HeavyGate) -> Response:
    """The board deck as PowerPoint, drawn from the latest report (under review or approved)."""
    current = (await planning.latest_attempts(session, run.id)).get(StageName.REPORT)
    if (
        current is None
        or current.output is None
        or current.status not in {RunStatus.AWAITING_REVIEW, RunStatus.APPROVED}
    ):
        raise HTTPException(status.HTTP_409_CONFLICT, "The report has not been built")
    deck = Deck.model_validate(current.output["payload"]["deck"])
    await session.commit()  # frees the connection while the file is built
    async with gate.enter():
        content = await asyncio.to_thread(render, deck)
    return _attachment(content, PPTX, deck.company, "board-report", deck.prepared_on)


@router.put(
    "/plan-runs/{plan_run_id}/report/narrative",
    responses={409: {"description": "The report has not been built"}},
)
async def edit_report(
    run: PlanRunDep, body: ReportNarrativeIn, user: EditorUser, session: SessionDep
) -> PlanRunDetail:
    """Rewrite the report's headline, summary, funding or risk points (numbers stay computed)."""
    changes = cast(dict[Section, str | list[str]], body.changes())
    if not changes:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Nothing to change")
    try:
        await planning.edit_report(session, run, user, changes, seen_version=body.seen_version)
    except planning.PlanError as exc:
        raise _conflict(exc) from exc
    await session.commit()
    return await _detail(session, run)
