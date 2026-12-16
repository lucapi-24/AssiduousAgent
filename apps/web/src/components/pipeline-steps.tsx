import { PIPELINE_STAGES, type StageId } from "@/lib/pipeline";
import type { RunStatus } from "@/lib/types";

import { CheckIcon } from "./icons";

type StepStatus = RunStatus | "processed";

const DONE = new Set<StepStatus>(["approved", "processed"]);

const NOTE: Partial<Record<StepStatus, string>> = {
  approved: "Approved",
  processed: "Processed",
  awaiting_review: "Your review",
  running: "Working…",
  pending: "Queued",
  failed: "Failed",
  stale: "Needs a re-run",
};

/** The six stages in order, as a progress strip, with each stage's status when a run is shown. */
export function PipelineSteps({
  statuses = {},
  current,
}: {
  statuses?: Partial<Record<StageId, StepStatus>>;
  current?: StageId;
}) {
  return (
    <ol
      aria-label="Plan stages"
      className="grid grid-cols-2 gap-x-3 gap-y-4 rounded-xl border border-line bg-surface p-4 sm:grid-cols-3 lg:grid-cols-6"
    >
      {PIPELINE_STAGES.map((stage, index) => {
        const status = statuses[stage.id];
        const done = status !== undefined && DONE.has(status);
        const isCurrent = current === stage.id && !done;
        const marker = done
          ? "bg-emerald-200 text-emerald-800"
          : isCurrent
            ? "bg-brand text-white"
            : status === "failed"
              ? "bg-red-50 text-red-700"
              : "border border-zinc-300 text-zinc-500";
        return (
          <li
            key={stage.id}
            aria-current={current === stage.id ? "step" : undefined}
            className="flex min-w-0 items-start gap-2"
          >
            <span
              className={`flex size-6 shrink-0 items-center justify-center rounded-full text-xs font-bold ${marker}`}
            >
              {done ? <CheckIcon className="size-3.5" /> : index + 1}
            </span>
            <span className="flex min-w-0 flex-col">
              <span
                className={`text-sm leading-snug font-semibold ${status || isCurrent ? "text-ink" : "text-zinc-500"}`}
              >
                {stage.label}
              </span>
              {status && (
                <span
                  className={`text-xs ${status === "awaiting_review" ? "font-semibold text-brand" : "text-zinc-600"}`}
                >
                  {NOTE[status] ?? status.replace(/_/g, " ")}
                </span>
              )}
            </span>
          </li>
        );
      })}
    </ol>
  );
}
