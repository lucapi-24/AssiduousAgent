import { PIPELINE_STAGES, type StageId } from "@/lib/pipeline";
import type { RunStatus } from "@/lib/types";

import { StatusBadge } from "./ui";

/** The six stages in order, with each stage's status when a run is shown. */
export function PipelineSteps({
  statuses = {},
  current,
}: {
  statuses?: Partial<Record<StageId, RunStatus | "processed">>;
  current?: StageId;
}) {
  return (
    <ol aria-label="Plan stages" className="grid gap-3 sm:grid-cols-3 lg:grid-cols-6">
      {PIPELINE_STAGES.map((stage, index) => {
        const status = statuses[stage.id];
        return (
          <li
            key={stage.id}
            aria-current={current === stage.id ? "step" : undefined}
            className={`flex flex-col gap-1 rounded-lg border bg-white p-3 text-sm dark:bg-zinc-950 ${
              current === stage.id
                ? "border-zinc-900 dark:border-zinc-100"
                : "border-zinc-200 dark:border-zinc-800"
            }`}
          >
            <span>
              <span className="text-zinc-500">{index + 1}.</span> {stage.label}
            </span>
            {status && <StatusBadge status={status} />}
          </li>
        );
      })}
    </ol>
  );
}
