"use client";

import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { useRef, useState, type ReactNode } from "react";

import { api, postJson } from "@/lib/client";
import { PIPELINE_STAGES, PLAN_SECTIONS } from "@/lib/pipeline";
import type {
  AgentEvent,
  Company,
  DocumentOut,
  ForecastPayload,
  PlanRun,
  PlanRunDetail,
} from "@/lib/types";

import { latestPlan } from "./app-shell";
import { EventsFeed, StageEvents } from "./events-feed";
import { ForecastSummary } from "./forecast-view";
import { DownloadIcon } from "./icons";
import { PipelineSteps } from "./pipeline-steps";
import { documentFileUrl } from "./source-viewer";
import { Badge, Button, Card, ErrorText, Muted, StatusBadge } from "./ui";
import { usePoll } from "./use-poll";

const BUSY = new Set(["uploaded", "processing"]);
const WORKING = new Set(["pending", "running"]);

interface CompanyData {
  company: Company;
  documents: DocumentOut[];
  runs: PlanRun[];
  plan: PlanRunDetail | null;
}

const stageLabel = (id: string) => PIPELINE_STAGES.find((s) => s.id === id)?.label ?? id;

/** The company's home: where its plan stands, what to do next, and its documents. */
export function CompanyView() {
  const { companyId } = useParams<{ companyId: string }>();
  const router = useRouter();
  const fileInput = useRef<HTMLInputElement>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [openDocument, setOpenDocument] = useState<string | null>(null);
  const [showArchived, setShowArchived] = useState(false);

  const { data, error, refresh } = usePoll<CompanyData>(
    async () => {
      const [company, documents, runs] = await Promise.all([
        api<Company>(`/companies/${companyId}`),
        api<DocumentOut[]>(`/companies/${companyId}/documents`),
        api<PlanRun[]>(`/companies/${companyId}/plan-runs`),
      ]);
      const latest = latestPlan(runs ?? []);
      const plan = latest ? await api<PlanRunDetail>(`/plan-runs/${latest.id}`) : null;
      return { company, documents, runs, plan };
    },
    {
      active: (d) =>
        d.documents.some((doc) => BUSY.has(doc.status)) ||
        !!d.plan?.stages.some((s) => WORKING.has(s.status)),
    },
  );

  // The button opens the file picker; choosing files uploads them straight away.
  const upload = async () => {
    const files = Array.from(fileInput.current?.files ?? []);
    if (files.length === 0) return;
    setBusy(true);
    setUploading(true);
    setActionError(null);
    try {
      for (const file of files) {
        const form = new FormData();
        form.append("file", file);
        await api<DocumentOut>(`/companies/${companyId}/documents`, {
          method: "POST",
          body: form,
        });
      }
      if (fileInput.current) fileInput.current.value = "";
    } catch (e) {
      setActionError(e instanceof Error ? e.message : "Upload failed");
    } finally {
      setBusy(false);
      setUploading(false);
      await refresh();
    }
  };

  const startPlan = async () => {
    setBusy(true);
    setActionError(null);
    try {
      const run = await postJson<PlanRunDetail>(`/companies/${companyId}/plan-runs`, {});
      router.push(`/plans/${run.id}`);
    } catch (e) {
      setActionError(e instanceof Error ? e.message : "Could not start the plan");
      setBusy(false);
    }
  };

  const setArchived = async (path: string, archived: boolean) => {
    setBusy(true);
    setActionError(null);
    try {
      await postJson(`${path}/archived`, { archived }, "PUT");
    } catch (e) {
      setActionError(e instanceof Error ? e.message : "Could not change it");
    } finally {
      setBusy(false);
      await refresh();
    }
  };

  const reprocess = async (documentId: string) => {
    setBusy(true);
    setActionError(null);
    try {
      await postJson(`/documents/${documentId}/reprocess`, {});
    } catch (e) {
      setActionError(e instanceof Error ? e.message : "Could not reprocess it");
    } finally {
      setBusy(false);
      await refresh();
    }
  };

  if (error) return <ErrorText error={error} />;
  if (!data) return <Muted>Loading…</Muted>;
  const { company, documents, runs, plan } = data;
  const processed = documents.filter((d) => d.status === "processed" && !d.archived_at).length;
  const changedSincePlan =
    !!plan &&
    documents.some((d) =>
      [d.processed_at, d.archived_at].some((t) => !!t && t > plan.created_at),
    );
  const activeRuns = runs.filter((r) => !r.archived_at);
  const archivedRuns = runs.filter((r) => r.archived_at);
  const statuses = Object.fromEntries(plan?.stages.map((s) => [s.stage, s.status]) ?? []);
  const forecast = plan?.stages.find((s) => s.stage === "forecast")?.output?.payload as
    | ForecastPayload
    | undefined;
  const report = plan?.stages.find((s) => s.stage === "report" && s.output);
  const current = plan?.stages.find((s) => s.stage === plan.current_stage);

  const uploadButton = (variant: "primary" | "secondary", label: string) => (
    <Button variant={variant} onClick={() => fileInput.current?.click()} disabled={busy}>
      {uploading ? "Uploading…" : label}
    </Button>
  );

  return (
    <>
      <header className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <p className="text-sm font-semibold text-zinc-600">
            {plan
              ? `5-year plan · started ${new Date(plan.created_at).toLocaleDateString()}`
              : "No plan yet"}
          </p>
          <h1 className="text-3xl font-extrabold tracking-tight">{company.name}</h1>
        </div>
        <div className="flex flex-wrap gap-2.5">
          {report && plan && (
            <a
              href={`/api/backend/plan-runs/${plan.id}/report/download`}
              className="inline-flex min-h-9 items-center gap-1.5 rounded-lg border border-zinc-300 bg-white px-3.5 text-sm font-semibold text-brand hover:bg-zinc-50"
            >
              <DownloadIcon className="size-3.5" /> Board report
            </a>
          )}
          {plan && (
            <Button variant="secondary" onClick={startPlan} disabled={busy || processed === 0}>
              Start a new plan
            </Button>
          )}
        </div>
      </header>

      <input
        ref={fileInput}
        type="file"
        accept="application/pdf"
        multiple
        aria-label="PDF files"
        className="hidden"
        onChange={() => void upload()}
      />
      <ErrorText error={actionError} />

      {plan && <PipelineSteps statuses={{ ingestion: "processed", ...statuses }} current={plan.current_stage} />}

      <div className="grid items-start gap-5 xl:grid-cols-[minmax(0,1fr)_19rem]">
        <div className="flex min-w-0 flex-col gap-5">
          <NextStep
            plan={plan}
            documents={documents.length}
            processed={processed}
            uploadButton={uploadButton("primary", "Upload documents")}
            onStart={startPlan}
            busy={busy}
            documentsChanged={changedSincePlan}
          />
          {forecast && <ForecastSummary payload={forecast} />}

          <section id="documents" className="scroll-mt-6">
            <Card title="Documents" actions={uploadButton("secondary", "Upload PDFs")}>
              {documents.length === 0 && (
                <Muted>Upload annual reports, interim results, prospectuses or AGM statements.</Muted>
              )}
              <ul className="divide-y divide-zinc-100">
                {documents.map((d) => (
                  <li key={d.id} className={`py-2.5 ${d.archived_at ? "opacity-60" : ""}`}>
                    <div className="flex items-center justify-between gap-4">
                      <button
                        className="truncate text-left text-sm font-semibold hover:text-brand hover:underline"
                        onClick={() => setOpenDocument(openDocument === d.id ? null : d.id)}
                      >
                        {d.filename}
                      </button>
                      <span className="flex shrink-0 items-center gap-2 text-xs text-zinc-600">
                        {d.document_type?.replace(/_/g, " ")}
                        {d.page_count !== null && ` · ${d.page_count} pages`}
                        <a
                          href={documentFileUrl(d.id)}
                          target="_blank"
                          rel="noopener noreferrer"
                          className="font-semibold text-brand hover:underline"
                          aria-label={`Open ${d.filename}`}
                        >
                          PDF
                        </a>
                        {d.archived_at ? (
                          <Badge>set aside</Badge>
                        ) : (
                          <StatusBadge status={d.status} />
                        )}
                        {d.extraction_outdated && !d.archived_at && !BUSY.has(d.status) && (
                          <span title="Processed with an earlier version of the extraction. Reprocess to apply the current one; plans started afterwards use the new figures.">
                            <Badge tone="warn">older extraction</Badge>
                          </span>
                        )}
                        {(d.status === "processed" || d.status === "discarded") && !d.archived_at && (
                          <LinkButton
                            onClick={() => void reprocess(d.id)}
                            disabled={busy}
                            label={`Reprocess ${d.filename}`}
                          >
                            Reprocess
                          </LinkButton>
                        )}
                        {d.status === "failed" && !d.archived_at && (
                          <LinkButton
                            onClick={() => void reprocess(d.id)}
                            disabled={busy}
                            label={`Retry ${d.filename}`}
                          >
                            Retry
                          </LinkButton>
                        )}
                        {!BUSY.has(d.status) && (
                          <LinkButton
                            onClick={() => void setArchived(`/documents/${d.id}`, !d.archived_at)}
                            disabled={busy}
                            label={`${d.archived_at ? "Use again" : "Set aside"} ${d.filename}`}
                          >
                            {d.archived_at ? "Use again" : "Set aside"}
                          </LinkButton>
                        )}
                      </span>
                    </div>
                    {d.error && <ErrorText error={d.error} />}
                    {openDocument === d.id && (
                      <DocumentActivity documentId={d.id} live={BUSY.has(d.status)} />
                    )}
                  </li>
                ))}
              </ul>
            </Card>
          </section>
        </div>

        <aside aria-label="Agent" className="flex flex-col gap-5">
          <Card
            title="Agent"
            actions={current && <StatusBadge status={current.status} />}
          >
            {plan && current ? (
              <>
                <p className="mb-1 text-xs font-semibold text-zinc-600">{stageLabel(current.stage)}</p>
                <StageEvents
                  key={`${current.stage}-${current.attempt}`}
                  planId={plan.id}
                  stage={current.stage}
                  live={WORKING.has(current.status)}
                />
              </>
            ) : (
              <Muted>The agents start once you start a plan.</Muted>
            )}
          </Card>
          {runs.length > 0 && (
            <Card title="Plans">
              <PlanList
                runs={activeRuns}
                currentId={plan?.id}
                action="Archive"
                onAction={(r) => void setArchived(`/plan-runs/${r.id}`, true)}
                busy={busy}
              />
              {activeRuns.length === 0 && <Muted>Every plan is archived.</Muted>}
              {archivedRuns.length > 0 && (
                <div className="mt-2 border-t border-zinc-100 pt-2">
                  <LinkButton onClick={() => setShowArchived(!showArchived)}>
                    {showArchived ? "Hide" : "Show"} archived ({archivedRuns.length})
                  </LinkButton>
                  {showArchived && (
                    <PlanList
                      runs={archivedRuns}
                      action="Restore"
                      onAction={(r) => void setArchived(`/plan-runs/${r.id}`, false)}
                      busy={busy}
                    />
                  )}
                </div>
              )}
            </Card>
          )}
        </aside>
      </div>
    </>
  );
}

function LinkButton({
  onClick,
  disabled,
  label,
  children,
}: {
  onClick: () => void;
  disabled?: boolean;
  label?: string;
  children: ReactNode;
}) {
  return (
    <button
      onClick={onClick}
      disabled={disabled}
      aria-label={label}
      className="text-xs font-semibold text-brand hover:underline disabled:opacity-50"
    >
      {children}
    </button>
  );
}

function PlanList({
  runs,
  currentId,
  action,
  onAction,
  busy,
}: {
  runs: PlanRun[];
  currentId?: string;
  action: "Archive" | "Restore";
  onAction: (run: PlanRun) => void;
  busy: boolean;
}) {
  return (
    <ul className="divide-y divide-zinc-100">
      {[...runs]
        .sort((a, b) => b.created_at.localeCompare(a.created_at))
        .map((r) => {
          const when = new Date(r.created_at).toLocaleString([], {
            dateStyle: "medium",
            timeStyle: "short",
          });
          return (
            <li key={r.id} className="flex items-center justify-between gap-2 py-2 text-sm">
              <span className="flex flex-col">
                <Link href={`/plans/${r.id}`} className="font-semibold hover:underline">
                  {when}
                </Link>
                {r.id === currentId && <span className="text-xs text-zinc-500">shown here</span>}
              </span>
              <span className="flex items-center gap-2">
                <StatusBadge status={r.status} />
                <LinkButton
                  onClick={() => onAction(r)}
                  disabled={busy}
                  label={`${action} plan of ${when}`}
                >
                  {action}
                </LinkButton>
              </span>
            </li>
          );
        })}
    </ul>
  );
}

/** One clear next action for the person, whatever state the company is in. */
function NextStep({
  plan,
  documents,
  processed,
  uploadButton,
  onStart,
  busy,
  documentsChanged,
}: {
  plan: PlanRunDetail | null;
  documents: number;
  processed: number;
  uploadButton: ReactNode;
  onStart: () => void;
  busy: boolean;
  documentsChanged: boolean;
}) {
  let title: string;
  let detail: string;
  let action: ReactNode = null;

  if (!plan && documents === 0) {
    title = "Upload the company's documents";
    detail = "Annual reports, interim results or prospectuses. The agents read them first.";
    action = uploadButton;
  } else if (!plan) {
    title = processed > 0 ? "Start the 5-year plan" : "The agents are reading the documents";
    detail =
      processed > 0
        ? `${processed} document${processed > 1 ? "s" : ""} ready. Each stage waits for your review.`
        : "The plan can start once at least one document is processed.";
    action = (
      <Button onClick={onStart} disabled={busy || processed === 0}>
        Start the plan
      </Button>
    );
  } else {
    const current = plan.stages.find((s) => s.stage === plan.current_stage);
    const label = stageLabel(plan.current_stage);
    const section = PLAN_SECTIONS.find((s) => s.id === plan.current_stage);
    const href = `/plans/${plan.id}${section ? `?stage=${section.id}` : ""}`;
    if (plan.status === "approved") {
      title = "The plan is complete";
      detail = "Every stage is approved. Download the board report or start a new plan.";
    } else if (current?.status === "awaiting_review") {
      const checks = current.checks ?? [];
      const failed = checks.filter((c) => !c.passed).length;
      title = `Review the ${label.toLowerCase()}`;
      detail = checks.length
        ? `${checks.length - failed} of ${checks.length} checks passed. Approving it starts the next stage.`
        : "Approving it starts the next stage.";
    } else if (current && WORKING.has(current.status)) {
      title = `The agents are working on the ${label.toLowerCase()}`;
      detail = "Follow them in the agent panel; you will review the result here.";
    } else {
      title = `Continue with the ${label.toLowerCase()}`;
      detail = "Open the stage to run it again or review it.";
    }
    action = (
      <Link
        href={href}
        className="inline-flex min-h-10 items-center rounded-lg bg-brand px-4 text-sm font-bold text-white hover:bg-brand-strong"
      >
        Open {section?.label.toLowerCase() ?? "plan"}
      </Link>
    );
  }

  return (
    <section
      aria-label="Your next step"
      className="flex flex-wrap items-center justify-between gap-4 rounded-xl border border-sky-200 bg-sky-100 px-5 py-4"
    >
      <div>
        <p className="text-[11px] font-extrabold tracking-[0.08em] text-brand uppercase">
          Your next step
        </p>
        <p className="mt-0.5 text-base font-bold">{title}</p>
        <p className="text-sm text-zinc-700">{detail}</p>
        {documentsChanged && (
          <p className="mt-1 text-sm font-medium text-amber-800">
            The documents changed after this plan started. Stages read them when they run, so
            start a new plan (and archive this one) to build it from the current documents.
          </p>
        )}
      </div>
      {action}
    </section>
  );
}

function DocumentActivity({ documentId, live }: { documentId: string; live: boolean }) {
  const { data } = usePoll(() => api<AgentEvent[]>(`/documents/${documentId}/events`), {
    active: () => live,
  });
  return (
    <div className="mt-2 rounded-lg bg-zinc-50 px-3 py-1">
      <EventsFeed events={data ?? []} />
    </div>
  );
}
