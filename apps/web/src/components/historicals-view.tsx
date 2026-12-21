"use client";

import { Fragment, useState, type FormEvent } from "react";

import { uniqueCitations } from "@/lib/citations";
import { formatAmount, formatKpi, humanise } from "@/lib/format";
import type { HistoricalLine, HistoricalsPayload, Origin } from "@/lib/types";

import { ChecksList, IssuesList } from "./checks-list";
import { CitationItem } from "./citation";
import { Badge, Button, ErrorText, type Tone } from "./ui";

const STATEMENTS = [
  ["income_statement", "Income statement"],
  ["balance_sheet", "Balance sheet"],
  ["cash_flow", "Cash flow"],
  ["operating", "Operating data"],
] as const;

const ORIGIN_TONE: Record<Origin, Tone> = {
  reported: "neutral",
  derived: "info",
  computed: "neutral",
  plug: "warn",
  override: "info",
};

export interface HistoricalOverride {
  line: string;
  period_end: string;
  value: string;
  reason: string;
}

interface Selected {
  line: string;
  year: string;
}

export function HistoricalsView({
  payload,
  documents,
  onOverride,
}: {
  payload: HistoricalsPayload;
  documents: Record<string, string>;
  onOverride?: (override: HistoricalOverride) => Promise<void>;
}) {
  const [selected, setSelected] = useState<Selected | null>(null);
  const { years } = payload;
  const cell = (line: string, label: string): HistoricalLine | undefined =>
    years.find((y) => y.label === label)?.lines.find((l) => l.line === line);

  return (
    <div className="flex flex-col gap-6">
      <div className="flex flex-col gap-3">
        <ChecksList checks={payload.checks} />
        <IssuesList issues={payload.issues} />
      </div>

      <div className="overflow-x-auto">
        <table className="w-full text-sm tabular-nums">
          <caption className="sr-only">Historical statements</caption>
          <thead>
            <tr className="border-b border-zinc-200">
              <th className="py-2 text-left font-medium">{payload.currency ?? ""}</th>
              {years.map((y) => (
                <th key={y.label} className="py-2 text-right font-medium">
                  {y.label}
                  {!y.complete && (
                    <span className="block text-xs font-normal text-amber-700">incomplete</span>
                  )}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {STATEMENTS.map(([statement, title]) => {
              const present = new Set(
                years.flatMap((y) =>
                  y.lines.filter((l) => l.statement === statement).map((l) => l.line),
                ),
              );
              const lines = payload.line_order.filter((l) => present.has(l));
              if (lines.length === 0) return null;
              return (
                <Fragment key={statement}>
                  <tr>
                    <th colSpan={years.length + 1} className="pt-4 pb-1 text-left font-semibold">
                      {title}
                    </th>
                  </tr>
                  {lines.map((line) => (
                    <Fragment key={line}>
                      <tr className="border-b border-zinc-100">
                        <td className="py-1 pr-4">{humanise(line)}</td>
                        {years.map((y) => {
                          const value = cell(line, y.label);
                          const isSelected = selected?.line === line && selected.year === y.label;
                          return (
                            <td key={y.label} className="py-1 text-right">
                              <button
                                onClick={() =>
                                  setSelected(isSelected ? null : { line, year: y.label })
                                }
                                aria-label={`${humanise(line)} ${y.label}`}
                                className={`rounded px-1 hover:bg-zinc-100 ${isSelected ? "ring-1 ring-zinc-400" : ""}`}
                              >
                                {value ? formatAmount(value.amount) : "·"}
                                {value && value.origin !== "reported" && (
                                  <span className="ml-1">
                                    <Badge tone={ORIGIN_TONE[value.origin]}>{value.origin}</Badge>
                                  </span>
                                )}
                              </button>
                            </td>
                          );
                        })}
                      </tr>
                      {selected?.line === line && (
                        // Right under the row, so the figure and where it comes from stay together.
                        <tr>
                          <td colSpan={years.length + 1} className="py-2">
                            <LineDetail
                              key={`${selected.line}-${selected.year}`}
                              line={selected.line}
                              year={years.find((y) => y.label === selected.year)!}
                              value={cell(selected.line, selected.year)}
                              payload={payload}
                              documents={documents}
                              onOverride={onOverride}
                            />
                          </td>
                        </tr>
                      )}
                    </Fragment>
                  ))}
                </Fragment>
              );
            })}
          </tbody>
        </table>
      </div>

      <KpiTable payload={payload} />
    </div>
  );
}

function LineDetail({
  line,
  year,
  value,
  payload,
  documents,
  onOverride,
}: {
  line: string;
  year: HistoricalsPayload["years"][number];
  value: HistoricalLine | undefined;
  payload: HistoricalsPayload;
  documents: Record<string, string>;
  onOverride?: (override: HistoricalOverride) => Promise<void>;
}) {
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const submit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!onOverride) return;
    const form = new FormData(event.currentTarget);
    const amount = String(form.get("value")).replace(/[,\s]/g, "");
    if (!/^-?\d+(\.\d+)?$/.test(amount)) {
      setError("Enter a number in units, e.g. -178355");
      return;
    }
    setBusy(true);
    try {
      await onOverride({
        line,
        period_end: year.end,
        value: amount,
        reason: String(form.get("reason")),
      });
    } catch (e) {
      setError(e instanceof Error ? e.message : "Override failed");
      setBusy(false);
    }
  };
  const sources = uniqueCitations(
    (value?.sources ?? []).map((id) => payload.sources[id]).filter((s) => s !== undefined),
  );

  return (
    <section aria-label="Line detail" className="rounded-lg border border-zinc-200 p-4">
      <h3 className="font-semibold">
        {humanise(line)} · {year.label}
      </h3>
      {value ? (
        <p className="text-sm text-zinc-600">
          {formatAmount(value.amount)} · {value.origin}
          {value.note && ` · ${value.note}`}
        </p>
      ) : (
        <p className="text-sm text-zinc-500">Not reported for this year.</p>
      )}
      {sources.length > 0 && (
        <ul className="mt-3 flex flex-col gap-3">
          {sources.map((s, i) => (
            <CitationItem key={i} citation={s} documents={documents} label={s.label} />
          ))}
        </ul>
      )}
      {onOverride && (
        <form onSubmit={submit} className="mt-4 flex flex-wrap items-end gap-3">
          <label className="flex flex-col gap-1 text-sm">
            New value
            <input
              name="value"
              required
              inputMode="decimal"
              defaultValue={value?.amount.replace(/\.0+$/, "") ?? ""}
              className="w-40 rounded-md border border-zinc-300 px-2 py-1.5"
            />
          </label>
          <label className="flex flex-1 flex-col gap-1 text-sm">
            Reason
            <input
              name="reason"
              required
              minLength={3}
              className="rounded-md border border-zinc-300 px-2 py-1.5"
            />
          </label>
          <Button type="submit" variant="secondary" disabled={busy}>
            Override and rebuild
          </Button>
          <ErrorText error={error} />
        </form>
      )}
    </section>
  );
}

function KpiTable({ payload }: { payload: HistoricalsPayload }) {
  const labels = payload.years.map((y) => y.label);
  const keys = [...new Set(labels.flatMap((l) => Object.keys(payload.kpis[l] ?? {})))];
  if (keys.length === 0) return null;
  return (
    <div className="overflow-x-auto">
      <table className="w-full text-sm tabular-nums">
        <caption className="pb-2 text-left font-semibold">KPIs</caption>
        <tbody>
          {keys.map((k) => (
            <tr key={k} className="border-b border-zinc-100">
              <td className="py-1 pr-4">{humanise(k)}</td>
              {labels.map((l) => {
                const v = payload.kpis[l]?.[k];
                return (
                  <td key={l} className="py-1 text-right">
                    {v === undefined ? "·" : formatKpi(k, v)}
                  </td>
                );
              })}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
