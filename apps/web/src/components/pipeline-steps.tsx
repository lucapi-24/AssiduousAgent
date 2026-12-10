import { PIPELINE_STAGES } from "@/lib/pipeline";

export function PipelineSteps() {
  return (
    <ol aria-label="Plan stages" className="grid gap-3 sm:grid-cols-3">
      {PIPELINE_STAGES.map((stage, index) => (
        <li
          key={stage.id}
          className="rounded-lg border border-zinc-200 bg-white p-4 text-sm dark:border-zinc-800 dark:bg-zinc-950"
        >
          <span className="text-zinc-500">{index + 1}.</span> {stage.label}
        </li>
      ))}
    </ol>
  );
}
