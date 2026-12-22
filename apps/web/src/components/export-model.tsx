"use client";

import { useState } from "react";

import { download } from "@/lib/client";
import type { PlanRunDetail, StageId } from "@/lib/types";

import { DownloadIcon } from "./icons";
import { Button, ErrorText } from "./ui";

const READY = new Set(["awaiting_review", "approved"]);

/** Downloads the plan's model as an Excel workbook with live formulas. */
export function ExportModel({ run }: { run: PlanRunDetail }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const ready = (id: StageId) =>
    READY.has(run.stages.find((s) => s.stage === id)?.status ?? "");
  const forecast = ready("forecast");
  const contents = !forecast
    ? "Available once the forecast has run"
    : ready("scenarios")
      ? "Three cases, live formulas"
      : "Base case, live formulas";
  return (
    <div className="flex flex-col items-end gap-1">
      <Button
        variant="secondary"
        disabled={!forecast || busy}
        onClick={async () => {
          setBusy(true);
          setError(null);
          try {
            await download(`/plan-runs/${run.id}/model/download`);
          } catch (e) {
            setError(e instanceof Error ? e.message : "The export failed");
          } finally {
            setBusy(false);
          }
        }}
      >
        <DownloadIcon className="size-3.5" /> {busy ? "Preparing…" : "Export to Excel"}
      </Button>
      {error ? <ErrorText error={error} /> : <span className="text-xs text-zinc-600">{contents}</span>}
    </div>
  );
}
