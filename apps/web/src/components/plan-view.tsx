"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { useState } from "react";

import { api, postJson } from "@/lib/client";
import { PIPELINE_STAGES } from "@/lib/pipeline";
import type {
  AgentEvent,
  AssumptionsPayload,
  DocumentOut,
  Driver,
  ForecastOverride,
  ForecastPayload,
  HistoricalsPayload,
  NarrativeEdit,
  PlanRunDetail,
  ReportPayload,
  ScenarioOverride,
  ScenariosPayload,
  StageId,
  StageRun,
} from "@/lib/types";

import { DriversView } from "./drivers-view";
import { EventsFeed } from "./events-feed";
import { ForecastView } from "./forecast-view";
import { HistoricalsView, type HistoricalOverride } from "./historicals-view";
import { PipelineSteps } from "./pipeline-steps";
import { ReportView } from "./report-view";
import { ScenariosView } from "./scenarios-view";
import { Button, Card, ErrorText, Muted, StatusBadge } from "./ui";
import { usePoll } from "./use-poll";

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
  const [tab, setTab] = useState<Tab | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);

  const { data, error, refresh } = usePoll<PlanData>(
    async () => {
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
    { active: (d) => d.run.stages.some((s) => WORKING.has(s.status)) },
  );

  const act = async (action: () => Promise<unknown>) => {
    setActionError(null);
    try {
      await action();
      await refresh();
    } catch (e) {
      setActionError(e instanceof Error ? e.message : "Action failed");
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
    act(() => postJson(`/plan-runs/${planId}/historicals/overrides`, o));
  const overrideDriver = (driver: string, value: string, reason: string) =>
    act(() => postJson(`/plan-runs/${planId}/drivers/${driver}`, { value, reason }, "PUT"));
  const overrideForecast = (o: ForecastOverride) =>
    act(() => postJson(`/plan-runs/${planId}/forecast/overrides`, o));
  const overrideScenario = (o: ScenarioOverride) =>
    act(() => postJson(`/plan-runs/${planId}/scenarios/overrides`, o));
  const editReport = (edit: NarrativeEdit) =>
    act(() => postJson(`/plan-runs/${planId}/report/narrative`, edit, "PUT"));
  const rerun = (id: StageId) =>
    act(() => postJson(`/plan-runs/${planId}/stages/${id}/rerun`, {}));

  return (
    <div className="flex flex-col gap-6">
      <div>
        <Link href={`/companies/${run.company_id}`} className="text-sm text-zinc-500 hover:underline">
          ← Company
        </Link>
        <h1 className="text-2xl font-semibold tracking-tight">
          Plan of {new Date(run.created_at).toLocaleString()}
        </h1>
      </div>
      <PipelineSteps statuses={{ ingestion: "processed", ...statuses }} current={run.current_stage} />
      <ErrorText error={actionError} />
      <ApproveBar run={run} onApprove={(accept) =>
        act(() => postJson(`/plan-runs/${planId}/approve`, { accept_failed_checks: accept }))
      } />

      <div role="tablist" className="flex gap-2">
        {TABS.map((id) => (
          <button
            key={id}
            role="tab"
            aria-selected={shown === id}
            disabled={!stage(id) && !waiting(id)}
            onClick={() => setTab(id)}
            className={`rounded-md px-3 py-1.5 text-sm ${
              shown === id
                ? "bg-zinc-900 text-white dark:bg-zinc-100 dark:text-zinc-900"
                : "text-zinc-600 hover:bg-zinc-100 disabled:opacity-40 dark:hover:bg-zinc-800"
            }`}
          >
            {PIPELINE_STAGES.find((s) => s.id === id)?.label}
          </button>
        ))}
      </div>

      {current ? (
        <StagePanel
          stageRun={current}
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
    </div>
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
    <div className="flex flex-wrap items-center gap-4 rounded-lg border border-sky-200 bg-sky-50 p-4 text-sm dark:border-sky-900 dark:bg-sky-950">
      <span className="flex-1">
        <strong>{label}</strong> is ready for your review.{" "}
        {current.stage === "report"
          ? "Approving it completes the plan."
          : "Approving it starts the next stage."}
      </span>
      {failed > 0 && (
        <label className="flex items-center gap-2 text-red-700 dark:text-red-400">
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
    </div>
  );
}

function StagePanel({
  stageRun,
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
    <div className="flex flex-col gap-6">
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
        <ErrorText error={stageRun.error} />
        {WORKING.has(stageRun.status) && <Muted>The agents are working…</Muted>}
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
      <Card title="Agent activity">
        <StageEvents
          key={`${stageRun.stage}-${stageRun.attempt}`}
          planId={planId}
          stage={stageRun.stage}
          live={WORKING.has(stageRun.status)}
        />
      </Card>
    </div>
  );
}

function StageEvents({ planId, stage, live }: { planId: string; stage: StageId; live: boolean }) {
  const { data } = usePoll(
    () => api<AgentEvent[]>(`/plan-runs/${planId}/stages/${stage}/events`),
    { active: () => live, intervalMs: 1500 },
  );
  return <EventsFeed events={data ?? []} />;
}
