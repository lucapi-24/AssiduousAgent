"use client";

import { useParams, useRouter, useSearchParams } from "next/navigation";
import { useState } from "react";

import { api, postJson } from "@/lib/client";
import { waitingText } from "@/lib/format";
import { PIPELINE_STAGES } from "@/lib/pipeline";
import type {
  AssumptionsPayload,
  DocumentOut,
  Driver,
  ForecastOverride,
  ForecastPayload,
  HistoricalsPayload,
  NarrativeEdit,
  PlanRun,
  PlanRunDetail,
  ReportPayload,
  ScenarioOverride,
  ScenariosPayload,
  StageId,
  StageRun,
} from "@/lib/types";

import { AgentActivity } from "./agent-activity";
import { DriversView } from "./drivers-view";
import { ExportModel } from "./export-model";
import { ForecastView } from "./forecast-view";
import { HistoricalsView, type HistoricalOverride } from "./historicals-view";
import { PipelineSteps } from "./pipeline-steps";
import { ReportView } from "./report-view";
import { ScenariosView } from "./scenarios-view";
import { Button, Card, ErrorText, Muted, StatusBadge } from "./ui";
import { IDLE_MS, usePoll } from "./use-poll";

const WORKING = new Set(["pending", "running"]);
const TABS = ["historicals", "assumptions", "forecast", "scenarios", "report"] as const;
type Tab = (typeof TABS)[number];

interface PlanData {
  run: PlanRunDetail;
  documents: Record<string, string>;
  drivers: Driver[];
}

export function PlanView() {
  const { planId } = useParams<{ planId: string }>();
  const router = useRouter();
  const search = useSearchParams();
  // The open section lives in the address, so the sidebar and a shared link agree on it.
  const requested = search.get("stage");
  const tab: Tab | null = TABS.find((id) => id === requested) ?? null;
  const setTab = (id: Tab) => router.replace(`/plans/${planId}?stage=${id}`, { scroll: false });
  const [actionError, setActionError] = useState<string | null>(null);

  const { data, error, refresh } = usePoll<PlanData>(
    async (previous) => {
      // The plan with its outputs is big; ask for it only when its version says it changed.
      if (previous) {
        const now = await api<PlanRun>(`/plan-runs/${planId}/state`);
        if (now.version === previous.run.version) {
          return now.jobs_ahead === previous.run.jobs_ahead
            ? previous
            : { ...previous, run: { ...previous.run, ...now } };
        }
      }
      const run = await api<PlanRunDetail>(`/plan-runs/${planId}`);
      const [documents, drivers] = await Promise.all([
        api<DocumentOut[]>(`/companies/${run.company_id}/documents`),
        api<Driver[]>(`/plan-runs/${planId}/drivers`),
      ]);
      return {
        run,
        documents: Object.fromEntries(documents.map((d) => [d.id, d.filename])),
        drivers,
      };
    },
    { active: (d) => d.run.stages.some((s) => WORKING.has(s.status)), idleMs: IDLE_MS },
  );

  // What this person was looking at. The API refuses the change if the plan has moved on.
  const seen = { seen_version: data?.run.version };
  const act = async (action: () => Promise<unknown>) => {
    setActionError(null);
    try {
      await action();
      await refresh();
    } catch (e) {
      setActionError(e instanceof Error ? e.message : "Action failed");
      void refresh(); // refused because the plan moved on: show where it is now
      throw e;
    }
  };

  if (error) return <ErrorText error={error} />;
  if (!data) return <Muted>Loading…</Muted>;
  const { run, documents, drivers } = data;
  const stage = (id: StageId) => run.stages.find((s) => s.stage === id);
  const statuses = Object.fromEntries(run.stages.map((s) => [s.stage, s.status]));
  // A stage that is next but has not run yet (e.g. approved before it existed) can be started.
  const waiting = (id: StageId) =>
    !stage(id) && run.current_stage === id && run.status === "pending";
  const shown: Tab =
    tab ?? [...TABS].reverse().find((id) => stage(id) || waiting(id)) ?? "historicals";
  const current = stage(shown);

  const overrideHistorical = (o: HistoricalOverride) =>
    act(() => postJson(`/plan-runs/${planId}/historicals/overrides`, { ...o, ...seen }));
  const overrideDriver = (driver: string, value: string, reason: string) =>
    act(() => postJson(`/plan-runs/${planId}/drivers/${driver}`, { value, reason, ...seen }, "PUT"));
  const overrideForecast = (o: ForecastOverride) =>
    act(() => postJson(`/plan-runs/${planId}/forecast/overrides`, { ...o, ...seen }));
  const overrideScenario = (o: ScenarioOverride) =>
    act(() => postJson(`/plan-runs/${planId}/scenarios/overrides`, { ...o, ...seen }));
  // Approving a stage starts the next one: open it, whichever section was on screen.
  const approve = async (accept: boolean) => {
    let next: StageId | undefined;
    await act(async () => {
      const body = { accept_failed_checks: accept, ...seen };
      next = (await postJson<PlanRunDetail>(`/plan-runs/${planId}/approve`, body)).current_stage;
    });
    const opened = TABS.find((id) => id === next);
    if (opened) setTab(opened);
  };
  const editReport = (edit: NarrativeEdit) =>
    act(() => postJson(`/plan-runs/${planId}/report/narrative`, { ...edit, ...seen }, "PUT"));
  const rerun = (id: StageId) =>
    act(() => postJson(`/plan-runs/${planId}/stages/${id}/rerun`, seen));

  return (
    <>
      <header className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <p className="text-sm font-semibold text-zinc-600">
            5-year plan · started {new Date(run.created_at).toLocaleString([], { dateStyle: "medium", timeStyle: "short" })}
          </p>
          <h1 className="text-3xl font-extrabold tracking-tight">
            {PIPELINE_STAGES.find((s) => s.id === shown)?.label}
          </h1>
        </div>
        <ExportModel run={run} />
      </header>
      {run.archived_at && (
        <div className="flex flex-wrap items-center gap-3 rounded-lg bg-amber-50 px-4 py-2 text-sm text-amber-900">
          <span>This plan is archived: it is kept, but hidden from the company&apos;s plans.</span>
          <Button
            variant="secondary"
            onClick={() =>
              act(() => postJson(`/plan-runs/${planId}/archived`, { archived: false }, "PUT")).catch(
                () => undefined,
              )
            }
          >
            Restore
          </Button>
        </div>
      )}
      <PipelineSteps statuses={{ ingestion: "processed", ...statuses }} current={run.current_stage} />
      <ErrorText error={actionError} />
      <ApproveBar run={run} onApprove={approve} />

      <div role="tablist" className="flex flex-wrap gap-1 border-b border-line">
        {TABS.map((id) => (
          <button
            key={id}
            role="tab"
            aria-selected={shown === id}
            disabled={!stage(id) && !waiting(id)}
            onClick={() => setTab(id)}
            className={`-mb-px min-h-10 border-b-2 px-3 text-sm font-semibold ${
              shown === id
                ? "border-brand text-brand"
                : "border-transparent text-zinc-600 hover:text-ink disabled:opacity-40"
            }`}
          >
            {PIPELINE_STAGES.find((s) => s.id === id)?.label}
          </button>
        ))}
      </div>

      {current ? (
        <StagePanel
          stageRun={current}
          jobsAhead={run.jobs_ahead}
          planId={planId}
          documents={documents}
          drivers={drivers}
          onOverrideHistorical={overrideHistorical}
          onOverrideDriver={overrideDriver}
          onOverrideForecast={overrideForecast}
          onOverrideScenario={overrideScenario}
          onEditReport={editReport}
          onRerun={() => rerun(current.stage)}
        />
      ) : waiting(shown) ? (
        <div className="flex items-center gap-3">
          <Muted>The previous stage is approved; this one has not run yet.</Muted>
          <Button onClick={() => rerun(shown).catch(() => undefined)}>Run this stage</Button>
        </div>
      ) : (
        <Muted>This stage has not run yet.</Muted>
      )}
    </>
  );
}

function ApproveBar({
  run,
  onApprove,
}: {
  run: PlanRunDetail;
  onApprove: (acceptFailedChecks: boolean) => Promise<void>;
}) {
  const [accept, setAccept] = useState(false);
  const [busy, setBusy] = useState(false);
  const current = run.stages.find((s) => s.stage === run.current_stage);
  if (!current || current.status !== "awaiting_review") return null;
  const failed = (current.checks ?? []).filter((c) => !c.passed).length;
  const label = PIPELINE_STAGES.find((s) => s.id === current.stage)?.label ?? current.stage;
  return (
    <section
      aria-label="Your next step"
      className="flex flex-wrap items-center gap-4 rounded-xl border border-sky-200 bg-sky-100 px-5 py-4 text-sm"
    >
      <span className="flex-1">
        <span className="block text-[11px] font-extrabold tracking-[0.08em] text-brand uppercase">
          Your next step
        </span>
        <span className="block text-base font-bold">Review the {label.toLowerCase()}</span>
        <span className="text-zinc-700">
          {current.stage === "report"
            ? "Approving it completes the plan."
            : "Approving it starts the next stage."}
        </span>
      </span>
      {failed > 0 && (
        <label className="flex items-center gap-2 font-semibold text-red-700">
          <input type="checkbox" checked={accept} onChange={(e) => setAccept(e.target.checked)} />
          Approve with {failed} failed check{failed > 1 ? "s" : ""}
        </label>
      )}
      <Button
        disabled={busy || (failed > 0 && !accept)}
        onClick={async () => {
          setBusy(true);
          try {
            await onApprove(accept);
          } catch {
            // shown by the parent
          } finally {
            setBusy(false);
          }
        }}
      >
        Approve
      </Button>
    </section>
  );
}

function StagePanel({
  stageRun,
  jobsAhead,
  planId,
  documents,
  drivers,
  onOverrideHistorical,
  onOverrideDriver,
  onOverrideForecast,
  onOverrideScenario,
  onEditReport,
  onRerun,
}: {
  stageRun: StageRun;
  jobsAhead?: number | null;
  planId: string;
  documents: Record<string, string>;
  drivers: Driver[];
  onOverrideHistorical: (o: HistoricalOverride) => Promise<void>;
  onOverrideDriver: (driver: string, value: string, reason: string) => Promise<void>;
  onOverrideForecast: (override: ForecastOverride) => Promise<void>;
  onOverrideScenario: (override: ScenarioOverride) => Promise<void>;
  onEditReport: (edit: NarrativeEdit) => Promise<void>;
  onRerun: () => Promise<void>;
}) {
  const editable = stageRun.status === "awaiting_review" || stageRun.status === "approved";
  const payload = stageRun.output?.payload;
  return (
    <>
      <AgentActivity
        key={`${stageRun.stage}-${stageRun.attempt}`}
        planId={planId}
        stage={stageRun.stage}
        live={WORKING.has(stageRun.status)}
        waiting={stageRun.status === "pending"}
      />
      <Card
        title={
          <span className="flex items-center gap-2">
            Attempt {stageRun.attempt} <StatusBadge status={stageRun.status} />
          </span>
        }
      >
        {(stageRun.status === "stale" || stageRun.status === "failed") && (
          <div className="mb-3 flex flex-wrap items-center gap-3 text-sm text-amber-700">
            <span>
              {stageRun.status === "stale"
                ? "An earlier stage changed after this ran."
                : "This attempt failed."}{" "}
              Run it again once the earlier stage is approved.
            </span>
            <Button variant="secondary" onClick={() => onRerun().catch(() => undefined)}>
              Run again
            </Button>
          </div>
        )}
        {stageRun.stage === "report" &&
          (stageRun.status === "awaiting_review" || stageRun.status === "approved") && (
            <div className="mb-3 flex flex-wrap items-center gap-3 text-sm">
              <Muted>Built from the plan as approved; regenerate to pick up changes.</Muted>
              <Button variant="secondary" onClick={() => onRerun().catch(() => undefined)}>
                Regenerate report
              </Button>
            </div>
          )}
        <ErrorText error={stageRun.error} />
        {stageRun.status === "running" && <Muted>The agents are working…</Muted>}
        {stageRun.status === "pending" && (
          <Muted>
            {waitingText(jobsAhead)}. It starts by itself; you can close this page meanwhile.
          </Muted>
        )}
        {payload !== undefined && stageRun.stage === "historicals" && (
          <HistoricalsView
            payload={payload as HistoricalsPayload}
            documents={documents}
            onOverride={editable ? onOverrideHistorical : undefined}
          />
        )}
        {payload !== undefined && stageRun.stage === "assumptions" && (
          <DriversView
            drivers={drivers}
            payload={payload as AssumptionsPayload}
            documents={documents}
            onOverride={editable ? onOverrideDriver : undefined}
          />
        )}
        {payload !== undefined && stageRun.stage === "forecast" && (
          <ForecastView
            payload={payload as ForecastPayload}
            onOverride={editable ? onOverrideForecast : undefined}
          />
        )}
        {payload !== undefined && stageRun.stage === "scenarios" && (
          <ScenariosView
            payload={payload as ScenariosPayload}
            onOverride={editable ? onOverrideScenario : undefined}
          />
        )}
        {payload !== undefined && stageRun.stage === "report" && (
          <ReportView
            payload={payload as ReportPayload}
            downloadUrl={`/api/backend/plan-runs/${planId}/report/download`}
            onEdit={editable ? onEditReport : undefined}
          />
        )}
      </Card>
    </>
  );
}
