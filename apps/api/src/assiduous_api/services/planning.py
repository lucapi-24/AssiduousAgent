"""Plan runs: start, run a stage in the worker, approve, override, and mark later stages stale.

The pipeline order is ``agents.PIPELINE``. Ingestion happens per document when it is uploaded,
so a plan run starts at the historicals. Each stage execution is a ``StageRun`` attempt that
ends in ``awaiting_review``; only a person's approval starts the next stage. An override creates
a new attempt of its stage and marks every later stage stale.
"""

from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

import structlog
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agents import PIPELINE, StageName
from agents.assumptions import AssumptionsConfig, AssumptionsResult, run_stage
from agents.assumptions import stage_output as assumptions_output
from agents.contracts import StageOutput
from agents.facts import FactRecord
from agents.forecast import DriverInput, ForecastConfig
from agents.forecast import run_stage as run_forecast
from agents.forecast import stage_output as forecast_output
from agents.historicals import HistoricalsResult, build_stage
from agents.historicals import stage_output as historicals_output
from agents.llm import StructuredLLM
from agents.report import ApprovedPlan, ReportConfig, narrative_from_payload
from agents.report import PlanError as ReportPlanError
from agents.report import build as build_report
from agents.report import edit as edit_narrative
from agents.report import run_stage as run_report
from agents.report import stage_output as report_output
from agents.report.content import document_label
from agents.report.stage import Section
from agents.scenarios import run_stage as run_scenarios
from agents.scenarios import stage_output as scenarios_output
from agents.workbook import ModelSource, base_case, cases_from_scenarios
from assiduous_api.models import (
    AgentEvent,
    Assumption,
    AssumptionOverride,
    AssumptionSource,
    Company,
    Document,
    DocumentStatus,
    ExtractedFact,
    ForecastOverride,
    HistoricalOverride,
    PlanRun,
    RunStatus,
    Scenario,
    StageRun,
    User,
)
from assiduous_api.services import jobs
from assiduous_api.services.consolidation import fact_schema
from fin_engine import DRIVER_SPECS, Driver, DriverKey, Line, Method, Override, Target
from fin_engine.forecast import Input, check_input
from fin_engine.scenarios import ScenarioName

log = structlog.get_logger()
MAX_ERROR_CHARS = 2000
# Stages the worker can run today; later ones are added as they are implemented.
RUNNABLE = (
    StageName.HISTORICALS,
    StageName.ASSUMPTIONS,
    StageName.FORECAST,
    StageName.SCENARIOS,
    StageName.REPORT,
)
ALL_YEARS = "all"  # period label of drivers that apply to every forecast year


class PlanError(Exception):
    """The request conflicts with the state of the run (shown to the user as a 409)."""


# --- Facts ---------------------------------------------------------------------------------


def _document_period_end(document: Document) -> date | None:
    raw = (document.classification or {}).get("financial_period_end")
    try:
        return date.fromisoformat(raw) if isinstance(raw, str) else None
    except ValueError:
        return None


async def fact_records(session: AsyncSession, company_id: UUID) -> list[FactRecord]:
    rows = (
        await session.execute(
            select(ExtractedFact, Document)
            .join(Document)
            .where(
                Document.company_id == company_id,
                Document.status == DocumentStatus.PROCESSED,
                Document.archived_at.is_(None),
            )
            .order_by(Document.created_at, ExtractedFact.page_number)
        )
    ).all()
    return [
        FactRecord(
            id=fact.id,
            document_id=document.id,
            document_type=document.document_type,
            document_period_end=_document_period_end(document),
            fact=fact_schema(fact),
            status=fact.verification,
            amount=fact.value,
        )
        for fact, document in rows
        if document.document_type is not None
    ]


async def historical_overrides(
    session: AsyncSession, plan_run_id: UUID
) -> dict[tuple[Line, date], Override]:
    rows = await session.scalars(
        select(HistoricalOverride)
        .where(HistoricalOverride.plan_run_id == plan_run_id)
        .order_by(HistoricalOverride.created_at)
    )
    # Later rows replace earlier ones for the same line and year.
    return {
        (Line(o.line), o.period_end): Override(o.value, o.reason, str(o.user_id or "unknown"))
        for o in rows
    }


async def forecast_overrides(
    session: AsyncSession, plan_run_id: UUID, scenario: Scenario = Scenario.BASE
) -> dict[tuple[Input, str | None], Override]:
    rows = await session.scalars(
        select(ForecastOverride)
        .where(ForecastOverride.plan_run_id == plan_run_id, ForecastOverride.scenario == scenario)
        .order_by(ForecastOverride.created_at)
    )
    return {
        (Input(o.input), o.year_label): Override(o.value, o.reason, str(o.user_id or "unknown"))
        for o in rows
    }


async def scenario_overrides(
    session: AsyncSession, plan_run_id: UUID
) -> dict[ScenarioName, dict[tuple[Input, str | None], Override]]:
    """Overrides of the upside and downside cases (the base case uses the forecast's)."""
    return {
        ScenarioName(s.value): await forecast_overrides(session, plan_run_id, s)
        for s in (Scenario.UPSIDE, Scenario.DOWNSIDE)
    }


async def approved_drivers(session: AsyncSession, run: PlanRun) -> dict[DriverKey, DriverInput]:
    """Current drivers (overrides applied) of the approved assumptions stage."""
    stage_run = (await latest_attempts(session, run.id)).get(StageName.ASSUMPTIONS)
    if stage_run is None or stage_run.status is not RunStatus.APPROVED:
        msg = "The drivers must be approved before the forecast runs"
        raise PlanError(msg)
    rows = await session.scalars(
        select(Assumption).where(
            Assumption.stage_run_id == stage_run.id, Assumption.scenario == Scenario.BASE
        )
    )
    return {DriverKey(a.driver): DriverInput(a.value, a.method, _target(a)) for a in rows}


def _target(a: Assumption) -> Target | None:
    if a.target_value is None or a.target_year is None:
        return None
    return Target(
        a.target_value, a.target_year, a.target_rationale or "", tuple(a.target_sources or ())
    )


def _driver_sources(driver: Driver) -> tuple[str, ...]:
    return (*driver.sources, *(driver.target.sources if driver.target else ()))


async def approved_plan(session: AsyncSession, run: PlanRun) -> ApprovedPlan:
    """The approved outputs the board report is built from."""
    latest = await latest_attempts(session, run.id)
    outputs: dict[StageName, dict[str, Any]] = {}
    for stage in (StageName.HISTORICALS, StageName.ASSUMPTIONS, StageName.SCENARIOS):
        attempt = latest.get(stage)
        if attempt is None or attempt.status is not RunStatus.APPROVED or not attempt.output:
            msg = f"Approve the {stage.value} before building the report"
            raise PlanError(msg)
        outputs[stage] = attempt.output["payload"]
    company = await session.get(Company, run.company_id)
    assert company is not None  # noqa: S101 - foreign key
    return ApprovedPlan(
        company=company.name,
        historicals=outputs[StageName.HISTORICALS],
        assumptions=outputs[StageName.ASSUMPTIONS],
        scenarios=outputs[StageName.SCENARIOS],
        prepared_on=datetime.now(UTC).date(),
        documents=await _document_names(session, run.company_id),
    )


async def _document_names(session: AsyncSession, company_id: UUID) -> dict[str, str]:
    """Document id → the name a reader knows it by ("Annual report FY2026")."""
    documents = await session.scalars(select(Document).where(Document.company_id == company_id))
    return {
        str(d.id): document_label(
            None if d.document_type is None else d.document_type.value,
            _document_period_end(d),
            d.filename,
        )
        for d in documents
    }


# --- Excel model -----------------------------------------------------------------------------


READY = frozenset({RunStatus.AWAITING_REVIEW, RunStatus.APPROVED})


async def model_source(session: AsyncSession, run: PlanRun) -> ModelSource:
    """What the Excel model is built from: the three cases, or the base until they have run."""
    latest = await latest_attempts(session, run.id)

    def output(stage: StageName) -> dict[str, Any] | None:
        attempt = latest.get(stage)
        if attempt is None or attempt.status not in READY or not attempt.output:
            return None
        payload: dict[str, Any] = attempt.output["payload"]
        return payload

    historicals, assumptions = output(StageName.HISTORICALS), output(StageName.ASSUMPTIONS)
    scenarios, forecast = output(StageName.SCENARIOS), output(StageName.FORECAST)
    if historicals is None or assumptions is None or forecast is None:
        msg = "The model can be exported once the forecast is up to date"
        raise PlanError(msg)
    company = await session.get(Company, run.company_id)
    assert company is not None  # noqa: S101 - foreign key
    users = await session.scalars(
        select(User).where(User.organisation_id == company.organisation_id)
    )
    return ModelSource(
        company=company.name,
        prepared_on=datetime.now(UTC).date(),
        historicals=historicals,
        assumptions={
            **assumptions,
            "drivers": await _reviewed_drivers(
                session, latest[StageName.ASSUMPTIONS].id, assumptions["drivers"]
            ),
        },
        cases=cases_from_scenarios(scenarios) if scenarios else base_case(forecast),
        documents=await _document_names(session, run.company_id),
        people={str(u.id): u.full_name or u.email for u in users},
    )


async def _reviewed_drivers(
    session: AsyncSession, stage_run_id: UUID, drivers: Sequence[dict[str, Any]]
) -> list[dict[str, Any]]:
    """The stage's drivers with the changes people made while reviewing them."""
    rows = await session.execute(
        select(Assumption.driver, AssumptionOverride)
        .join(AssumptionOverride, AssumptionOverride.assumption_id == Assumption.id)
        .where(Assumption.stage_run_id == stage_run_id, Assumption.scenario == Scenario.BASE)
        .order_by(AssumptionOverride.created_at)
    )
    changed: dict[str, AssumptionOverride] = {}
    for row in rows:
        changed[row.driver] = row.AssumptionOverride  # the last change wins
    return [
        d
        if (change := changed.get(d["key"])) is None
        else {
            **d,
            "value": str(change.new_value),
            "method": Method.OVERRIDE.value,
            "override": {
                "value": str(change.new_value),
                "reason": change.reason,
                "author": str(change.user_id or "unknown"),
            },
        }
        for d in drivers
    ]


# --- Changes by people -----------------------------------------------------------------------


class ChangedMeanwhileError(PlanError):
    """The plan is no longer the one the person was looking at."""

    def __init__(self) -> None:
        super().__init__(
            "Someone else, or the agents, changed this plan while you had it open. "
            "It has been refreshed: check it and try again"
        )


async def begin_change(session: AsyncSession, run: PlanRun, seen_version: int | None) -> None:
    """Every change to a plan starts here: one at a time, on the version the person saw.

    The row stays locked until the caller commits, so a second person waits a few milliseconds
    and then reads what the first one left. ``seen_version`` is None for callers that did not
    look at the plan first (scripts); they still go one at a time.
    """
    await session.refresh(run, with_for_update=True)
    if seen_version is not None and seen_version != run.version:
        raise ChangedMeanwhileError
    run.version += 1


# --- Run state -------------------------------------------------------------------------------


async def latest_attempts(session: AsyncSession, plan_run_id: UUID) -> dict[StageName, StageRun]:
    rows = await session.scalars(
        select(StageRun).where(StageRun.plan_run_id == plan_run_id).order_by(StageRun.attempt)
    )
    return {r.stage: r for r in rows}  # the highest attempt wins


async def _new_attempt(session: AsyncSession, run: PlanRun, stage: StageName) -> StageRun:
    previous = await session.scalar(
        select(func.max(StageRun.attempt)).where(
            StageRun.plan_run_id == run.id, StageRun.stage == stage
        )
    )
    attempt = StageRun(plan_run_id=run.id, stage=stage, attempt=(previous or 0) + 1)
    await _mark_later_stale(session, run, stage)
    await _drop_unfinished(session, run.id, stage)
    session.add(attempt)
    run.current_stage = stage
    run.status = RunStatus.PENDING
    await session.flush()
    return attempt


async def _queue_attempt(session: AsyncSession, run: PlanRun, stage: StageName) -> StageRun:
    """A new attempt and the job that will run it, saved together."""
    attempt = await _new_attempt(session, run, stage)
    organisation_id = await session.scalar(
        select(Company.organisation_id).where(Company.id == run.company_id)
    )
    assert organisation_id is not None  # noqa: S101 - foreign key
    await jobs.submit(session, organisation_id, stage_run_id=attempt.id)
    return attempt


async def _drop_unfinished(session: AsyncSession, plan_run_id: UUID, stage: StageName) -> None:
    """A newer attempt replaces one still waiting or running: its result would be out of date."""
    current = (await latest_attempts(session, plan_run_id)).get(stage)
    if current is not None and current.status in {RunStatus.PENDING, RunStatus.RUNNING}:
        current.status = RunStatus.STALE
        await jobs.cancel_stage_jobs(session, [current.id])


async def _mark_later_stale(session: AsyncSession, run: PlanRun, stage: StageName) -> None:
    later = PIPELINE[PIPELINE.index(stage) + 1 :]
    unfinished = []
    for stage_run in (await latest_attempts(session, run.id)).values():
        if stage_run.stage in later and stage_run.status is not RunStatus.STALE:
            if stage_run.status in {RunStatus.PENDING, RunStatus.RUNNING}:
                unfinished.append(stage_run.id)
            stage_run.status = RunStatus.STALE
    if unfinished:
        run.status = RunStatus.STALE  # nobody is working on it any more
        await jobs.cancel_stage_jobs(session, unfinished)


async def start_run(session: AsyncSession, company: Company, user: User) -> StageRun:
    # Two clicks, or two people, must not start the same plan twice.
    await session.refresh(company, with_for_update=True)
    starting = await session.scalar(
        select(StageRun.id)
        .join(PlanRun)
        .where(
            PlanRun.company_id == company.id,
            PlanRun.archived_at.is_(None),
            StageRun.stage == StageName.HISTORICALS,
            StageRun.attempt == 1,
            StageRun.status.in_([RunStatus.PENDING, RunStatus.RUNNING]),
        )
        .limit(1)
    )
    if starting is not None:
        msg = "A plan for this company is already starting"
        raise PlanError(msg)
    processed = await session.scalar(
        select(func.count())
        .select_from(Document)
        .where(
            Document.company_id == company.id,
            Document.status == DocumentStatus.PROCESSED,
            Document.archived_at.is_(None),
        )
    )
    if not processed:
        msg = "Upload and process at least one document first"
        raise PlanError(msg)
    run = PlanRun(company_id=company.id, created_by_id=user.id)
    session.add(run)
    await session.flush()
    return await _queue_attempt(session, run, StageName.HISTORICALS)


async def approve(
    session: AsyncSession,
    run: PlanRun,
    user: User,
    *,
    accept_failed_checks: bool,
    seen_version: int | None = None,
) -> StageRun | None:
    """Approve the current stage; returns the next stage's attempt when it can run."""
    await begin_change(session, run, seen_version)
    current = (await latest_attempts(session, run.id)).get(run.current_stage)
    if current is None or current.status is not RunStatus.AWAITING_REVIEW:
        msg = f"{run.current_stage} is not awaiting review"
        raise PlanError(msg)
    failed = [c for c in current.checks or [] if not c.get("passed", True)]
    if failed and not accept_failed_checks:
        msg = f"{len(failed)} checks failed; approve with accept_failed_checks to continue"
        raise PlanError(msg)
    current.status = RunStatus.APPROVED
    current.approved_by_id = user.id
    current.approved_at = datetime.now(UTC)
    position = PIPELINE.index(current.stage)
    if position + 1 == len(PIPELINE):
        run.status = RunStatus.APPROVED
        return None
    following = PIPELINE[position + 1]
    if following not in RUNNABLE:
        run.current_stage = following
        run.status = RunStatus.PENDING  # waits until the stage is implemented
        return None
    return await _queue_attempt(session, run, following)


async def rerun(
    session: AsyncSession, run: PlanRun, stage: StageName, *, seen_version: int | None = None
) -> StageRun:
    """Run a stage again: after it failed, went stale, or to retry its model calls."""
    await begin_change(session, run, seen_version)
    if stage not in RUNNABLE:
        msg = f"{stage} cannot run yet"
        raise PlanError(msg)
    latest = await latest_attempts(session, run.id)
    current = latest.get(stage)
    if current is not None and current.status in {RunStatus.PENDING, RunStatus.RUNNING}:
        msg = f"{stage} is already running"
        raise PlanError(msg)
    position = PIPELINE.index(stage)
    previous = PIPELINE[position - 1] if position > PIPELINE.index(StageName.HISTORICALS) else None
    if previous is not None and (
        previous not in latest or latest[previous].status is not RunStatus.APPROVED
    ):
        msg = f"Approve {previous} before running {stage}"
        raise PlanError(msg)
    return await _queue_attempt(session, run, stage)


async def override_forecast(
    session: AsyncSession,
    run: PlanRun,
    user: User,
    *,
    key: Input,
    year: str | None,
    value: Decimal,
    reason: str,
    scenario: Scenario = Scenario.BASE,
    seen_version: int | None = None,
) -> StageRun:
    """Record an input for one year (or all) and re-run the stage that uses it.

    Base inputs belong to the forecast (and make the scenarios stale); upside and downside
    inputs belong to the scenarios stage, which needs an approved forecast.
    """
    await begin_change(session, run, seen_version)
    latest = await latest_attempts(session, run.id)
    needed, stage = (
        (StageName.ASSUMPTIONS, StageName.FORECAST)
        if scenario is Scenario.BASE
        else (StageName.FORECAST, StageName.SCENARIOS)
    )
    previous = latest.get(needed)
    if previous is None or previous.status is not RunStatus.APPROVED:
        what = "drivers" if needed is StageName.ASSUMPTIONS else "forecast"
        msg = f"Approve the {what} before changing the {stage.value}"
        raise PlanError(msg)
    try:
        check_input(key, value)
    except ValueError as exc:
        raise PlanError(str(exc)) from exc
    forecast = latest.get(StageName.FORECAST)
    if year is not None and forecast is not None and forecast.output:
        years = [c["label"] for c in forecast.output["payload"]["columns"][1:]]
        if year not in years:
            msg = f"{year} is not a forecast year ({', '.join(years)})"
            raise PlanError(msg)
    session.add(
        ForecastOverride(
            plan_run_id=run.id,
            scenario=scenario,
            input=key.value,
            year_label=year,
            value=value,
            reason=reason,
            user_id=user.id,
        )
    )
    return await _queue_attempt(session, run, stage)


async def edit_report(
    session: AsyncSession,
    run: PlanRun,
    user: User,
    changes: dict[Section, str | list[str]],
    *,
    seen_version: int | None = None,
) -> StageRun:
    """A person's rewrite of the report's words: a new attempt, ready for review at once.

    The slides are rebuilt from the approved plan with the edited narrative; numbers cannot be
    edited here (they change through the overrides of earlier stages).
    """
    await begin_change(session, run, seen_version)
    current = (await latest_attempts(session, run.id)).get(StageName.REPORT)
    if current is None or current.status not in {
        RunStatus.AWAITING_REVIEW,
        RunStatus.APPROVED,
    }:
        msg = "The report can be edited once it has been built"
        raise PlanError(msg)
    assert current.output is not None  # noqa: S101 - set when awaiting review
    plan = await approved_plan(session, run)
    try:
        result = build_report(plan)
    except ReportPlanError as exc:
        raise PlanError(str(exc)) from exc
    result.narrative, result.origins = narrative_from_payload(current.output["payload"])
    edit_narrative(result, changes, user.full_name or user.email)
    output = report_output(result)
    attempt = await _new_attempt(session, run, StageName.REPORT)
    now = datetime.now(UTC)
    attempt.output = output.model_dump(mode="json")
    attempt.checks = output.payload["checks"]
    attempt.status = RunStatus.AWAITING_REVIEW
    attempt.started_at = attempt.finished_at = now
    run.status = RunStatus.AWAITING_REVIEW
    await session.flush()
    session.add(
        AgentEvent(
            stage_run_id=attempt.id,
            type="narrative_edited",
            payload={"sections": sorted(changes), "attempt": attempt.attempt},
        )
    )
    return attempt


async def override_historical(
    session: AsyncSession,
    run: PlanRun,
    user: User,
    *,
    line: Line,
    period_end: date,
    value: Decimal,
    reason: str,
    seen_version: int | None = None,
) -> StageRun:
    """Record the override and re-run the historicals with it."""
    await begin_change(session, run, seen_version)
    session.add(
        HistoricalOverride(
            plan_run_id=run.id,
            line=line.value,
            period_end=period_end,
            value=value,
            reason=reason,
            user_id=user.id,
        )
    )
    return await _queue_attempt(session, run, StageName.HISTORICALS)


async def override_driver(
    session: AsyncSession,
    run: PlanRun,
    user: User,
    *,
    key: DriverKey,
    value: Decimal,
    reason: str,
    seen_version: int | None = None,
) -> Assumption:
    await begin_change(session, run, seen_version)
    stage_run = (await latest_attempts(session, run.id)).get(StageName.ASSUMPTIONS)
    if stage_run is None or stage_run.status not in {
        RunStatus.AWAITING_REVIEW,
        RunStatus.APPROVED,
    }:
        msg = "Drivers can be changed once the assumptions stage has finished"
        raise PlanError(msg)
    spec = DRIVER_SPECS[key]
    if not spec.minimum <= value <= spec.maximum:
        msg = f"{value} is outside {spec.minimum}..{spec.maximum} for {key.value}"
        raise PlanError(msg)
    assumption = await session.scalar(
        select(Assumption).where(
            Assumption.stage_run_id == stage_run.id,
            Assumption.driver == key.value,
            Assumption.scenario == Scenario.BASE,
        )
    )
    if assumption is None:
        msg = f"No driver {key.value} in this run"
        raise PlanError(msg)
    session.add(
        AssumptionOverride(
            assumption_id=assumption.id,
            user_id=user.id,
            previous_value=assumption.value,
            new_value=value,
            reason=reason,
        )
    )
    if assumption.baseline is None:
        assumption.baseline = assumption.value
    assumption.value = value
    assumption.method = Method.OVERRIDE.value
    await _mark_later_stale(session, run, StageName.ASSUMPTIONS)
    return assumption


# --- Worker ----------------------------------------------------------------------------------


def _check_dicts(checks: Sequence[Any]) -> list[dict[str, Any]]:
    return [
        {"name": c.name, "passed": c.passed, "difference": str(c.difference), "detail": c.detail}
        for c in checks
    ]


async def _build_historicals(
    session: AsyncSession, run: PlanRun, records: Sequence[FactRecord]
) -> HistoricalsResult:
    return build_stage(records, overrides=await historical_overrides(session, run.id))


async def _persist_drivers(
    session: AsyncSession,
    stage_run: StageRun,
    result: AssumptionsResult,
    records: Sequence[FactRecord],
) -> None:
    by_id = {str(r.id): r for r in records}
    for driver in result.drivers:
        assumption = Assumption(
            plan_run_id=stage_run.plan_run_id,
            stage_run_id=stage_run.id,
            scenario=Scenario.BASE,
            driver=driver.key.value,
            period_label=ALL_YEARS,
            value=driver.value,
            unit=driver.unit.value,
            rationale=driver.rationale,
            method=driver.method.value,
            baseline=driver.baseline,
            target_value=None if driver.target is None else driver.target.value,
            target_year=None if driver.target is None else driver.target.year,
            target_rationale=None if driver.target is None else driver.target.rationale,
            target_sources=None if driver.target is None else list(driver.target.sources),
        )
        session.add(assumption)
        await session.flush()
        # Growth rates cite the same rows for two years; store each passage once.
        cited = {
            (c.document_id, c.page, c.quote): c
            for c in (by_id[s].citation() for s in _driver_sources(driver) if s in by_id)
        }
        for citation in cited.values():
            session.add(
                AssumptionSource(
                    assumption_id=assumption.id,
                    document_id=citation.document_id,
                    page=citation.page,
                    quote=citation.quote,
                )
            )


EventFn = Callable[[str, dict[str, Any]], Awaitable[None]]


@dataclass(frozen=True, slots=True)
class StageConfigs:
    assumptions: AssumptionsConfig
    forecast: ForecastConfig
    report: ReportConfig


async def _execute(
    session: AsyncSession,
    stage_run: StageRun,
    run: PlanRun,
    event: EventFn,
    *,
    llm: StructuredLLM,
    configs: StageConfigs,
) -> tuple[StageOutput, list[dict[str, Any]]]:
    """Run one stage and return its output and checks (nothing is committed here)."""
    if stage_run.stage is StageName.REPORT:
        return await _report(session, run, event, llm=llm, config=configs.report)
    records = await fact_records(session, run.company_id)
    await event("facts_loaded", {"facts": len(records)})
    historicals = await _build_historicals(session, run, records)
    if stage_run.stage is StageName.HISTORICALS:
        h = historicals.historicals
        await event(
            "historicals_built",
            {
                "years": [y.label for y in h.years],
                "checks_passed": sum(c.passed for c in h.checks),
                "checks_failed": sum(not c.passed for c in h.checks),
                "issues": len(h.issues),
            },
        )
        return historicals_output(historicals, records), _check_dicts(h.checks)

    if stage_run.stage is StageName.ASSUMPTIONS:
        await session.commit()  # nothing to save: frees the connection while the model thinks
        result = await run_stage(llm, historicals, records, configs.assumptions)
        await event(
            "drivers_reviewed",
            {
                "drivers": len(result.drivers),
                "from_documents": sum(d.method is not Method.HISTORICAL for d in result.drivers),
                "rejected": len(result.rejected),
                "model_calls": len(result.usage),
            },
        )
        output = assumptions_output(result, records)
        await _persist_drivers(session, stage_run, result, records)
        return output, output.payload["checks"]

    drivers = await approved_drivers(session, run)
    overrides = await forecast_overrides(session, run.id)
    await event("drivers_loaded", {"drivers": len(drivers), "overrides": len(overrides)})
    if stage_run.stage is StageName.SCENARIOS:
        return await _scenarios(
            session,
            run,
            event,
            historicals=historicals,
            drivers=drivers,
            base_overrides=overrides,
            records=records,
            llm=llm,
            configs=configs,
        )
    forecast = await run_forecast(
        llm, historicals, drivers, records, overrides=overrides, config=configs.forecast
    )
    f = forecast.forecast
    await event(
        "forecast_built",
        {
            "years": [y.label for y in f.years],
            "budget_months": len(f.months),
            "checks_passed": sum(c.passed for c in f.checks),
            "checks_failed": sum(not c.passed for c in f.checks),
            "funding_first_needed": f.funding.first_funding_period,
            "peak_funding": str(f.funding.peak_funding.quantize(Decimal(1))),
            "commentary_points": len(forecast.commentary),
            "model_calls": len(forecast.usage),
        },
    )
    return forecast_output(forecast, records), _check_dicts(f.checks)


async def _scenarios(
    session: AsyncSession,
    run: PlanRun,
    event: EventFn,
    *,
    historicals: HistoricalsResult,
    drivers: dict[DriverKey, DriverInput],
    base_overrides: dict[tuple[Input, str | None], Override],
    records: Sequence[FactRecord],
    llm: StructuredLLM,
    configs: StageConfigs,
) -> tuple[StageOutput, list[dict[str, Any]]]:
    by_case = await scenario_overrides(session, run.id)
    await session.commit()  # nothing to save: frees the connection while the model thinks
    result = await run_scenarios(
        llm,
        historicals,
        drivers,
        records,
        base_overrides=base_overrides,
        scenario_overrides=by_case,
        config=configs.forecast,
    )
    await event(
        "scenarios_built",
        {
            "cases": {
                name.value: {
                    "peak_funding": str(case.forecast.funding.peak_funding.quantize(Decimal(1))),
                    "cash_out_period": case.forecast.funding.cash_out_period,
                    "checks_failed": sum(not c.passed for c in case.forecast.checks),
                }
                for name, case in result.cases.items()
            },
            "overrides": {name.value: len(o) for name, o in by_case.items()},
            "commentary_points": len(result.commentary),
            "model_calls": len(result.usage),
        },
    )
    output = scenarios_output(result, records)
    return output, output.payload["checks"]


async def _report(
    session: AsyncSession, run: PlanRun, event: EventFn, *, llm: StructuredLLM, config: ReportConfig
) -> tuple[StageOutput, list[dict[str, Any]]]:
    plan = await approved_plan(session, run)
    await event("plan_loaded", {"company": plan.company, "documents": len(plan.documents)})
    result = await run_report(llm, plan, config)
    deck = result.deck
    await event(
        "report_built",
        {
            "slides": len(deck.slides),
            "narrative": dict(result.origins),
            "dropped_points": len(result.rejected),
            "model_calls": len(result.usage),
        },
    )
    output = report_output(result)
    return output, output.payload["checks"]


Finish = Callable[[AsyncSession], Awaitable[None]]


async def _nothing(_session: AsyncSession) -> None:
    """Used when a stage runs outside the queue (tests)."""


async def _still_wanted(session: AsyncSession, run: PlanRun, stage_run: StageRun) -> bool:
    """Lock the plan and check nobody replaced this attempt while it ran."""
    await session.refresh(run, with_for_update=True)
    await session.refresh(stage_run, ["status"])
    return stage_run.status is RunStatus.RUNNING


async def run_plan_stage(
    stage_run_id: UUID,
    *,
    sessionmaker: async_sessionmaker[AsyncSession],
    llm: StructuredLLM,
    config: AssumptionsConfig,
    forecast_config: ForecastConfig | None = None,
    report_config: ReportConfig | None = None,
    finish: Finish = _nothing,
) -> None:
    """Run one attempt. ``finish`` closes its job in the transaction that saves the result."""
    configs = StageConfigs(
        config,
        forecast_config or ForecastConfig(model=config.model),
        report_config or ReportConfig(model=config.model),
    )
    async with sessionmaker() as session:
        run = await session.scalar(
            select(PlanRun)
            .where(
                PlanRun.id
                == select(StageRun.plan_run_id).where(StageRun.id == stage_run_id).scalar_subquery()
            )
            .with_for_update()
        )
        stage_run = await session.get(StageRun, stage_run_id)
        if run is None or stage_run is None or stage_run.status is not RunStatus.PENDING:
            log.warning("plan.stage_not_pending", stage_run_id=str(stage_run_id))
            return
        bound = log.bind(stage_run_id=str(stage_run_id), stage=stage_run.stage.value)

        async def event(kind: str, payload: dict[str, Any]) -> None:
            session.add(AgentEvent(stage_run_id=stage_run_id, type=kind, payload=payload))
            await session.commit()
            bound.info(f"plan.{kind}", **payload)

        stage_run.status = RunStatus.RUNNING
        stage_run.started_at = datetime.now(UTC)
        run.status = RunStatus.RUNNING
        run.version += 1
        await event("started", {"attempt": stage_run.attempt})
        try:
            output, checks = await _execute(
                session, stage_run, run, event, llm=llm, configs=configs
            )
        except Exception as exc:
            await session.rollback()
            if not await _still_wanted(session, run, stage_run):
                bound.info("plan.stage_superseded")
                return
            await finish(session)
            run.version += 1
            stage_run.status = RunStatus.FAILED
            stage_run.error = f"{type(exc).__name__}: {exc}"[:MAX_ERROR_CHARS]
            stage_run.finished_at = datetime.now(UTC)
            run.status = RunStatus.FAILED
            await event("failed", {"error": stage_run.error})
            bound.exception("plan.stage_failed")
            return

        if not await _still_wanted(session, run, stage_run):
            await session.rollback()
            bound.info("plan.stage_superseded")
            return
        await finish(session)
        run.version += 1
        stage_run.output = output.model_dump(mode="json")
        stage_run.checks = checks
        stage_run.status = RunStatus.AWAITING_REVIEW
        stage_run.finished_at = datetime.now(UTC)
        run.status = RunStatus.AWAITING_REVIEW
        await event("completed", {"warnings": len(output.warnings)})
