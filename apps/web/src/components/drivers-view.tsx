"use client";

import { useState, type FormEvent } from "react";

import { uniqueCitations } from "@/lib/citations";
import { formatDriverValue, parseDriverInput } from "@/lib/format";
import type { AssumptionsPayload, Driver, DriverMethod } from "@/lib/types";

import { CitationItem } from "./citation";
import { Badge, Button, ErrorText, type Tone } from "./ui";

const METHOD: Record<DriverMethod, { tone: Tone; label: string; help: string }> = {
  historical: {
    tone: "neutral",
    label: "historical",
    help: "Computed from the historical statements",
  },
  document: { tone: "good", label: "document", help: "Number stated in the cited documents" },
  judgement: {
    tone: "warn",
    label: "model judgement",
    help: "Reasoned by the model from the cited context; the number itself is not in the documents",
  },
  override: { tone: "info", label: "override", help: "Set by a person" },
};

export function DriversView({
  drivers,
  payload,
  documents,
  onOverride,
}: {
  drivers: Driver[];
  payload: AssumptionsPayload | null;
  documents: Record<string, string>;
  onOverride?: (driver: string, value: string, reason: string) => Promise<void>;
}) {
  const [open, setOpen] = useState<string | null>(null);
  return (
    <div className="flex flex-col gap-6">
      <table className="w-full text-sm">
        <caption className="sr-only">Forecast drivers</caption>
        <thead>
          <tr className="border-b border-zinc-200 text-left">
            <th className="py-2 font-medium">Driver</th>
            <th className="py-2 text-right font-medium">Value</th>
            <th className="py-2 pl-4 font-medium">Source</th>
            <th className="py-2 pl-4 font-medium">Why</th>
          </tr>
        </thead>
        <tbody>
          {drivers.map((d) => (
            <DriverRow
              key={d.driver}
              driver={d}
              open={open === d.driver}
              onToggle={() => setOpen(open === d.driver ? null : d.driver)}
              documents={documents}
              onOverride={onOverride}
            />
          ))}
        </tbody>
      </table>

      {payload && payload.risks.length > 0 && (
        <section aria-label="Risks">
          <h3 className="mb-2 font-semibold">Risks</h3>
          <ul className="flex flex-col gap-3">
            {payload.risks.map((r, i) => (
              <li key={i} className="text-sm">
                {r.text}
                <ul className="mt-1 ml-4 flex flex-col gap-2">
                  {uniqueCitations(
                    r.sources.map((s) => payload.sources[s]).filter((s) => s !== undefined),
                  ).map((s, j) => (
                    <CitationItem key={j} citation={s} documents={documents} />
                  ))}
                </ul>
              </li>
            ))}
          </ul>
        </section>
      )}
      {payload && payload.rejected.length > 0 && (
        <section aria-label="Rejected proposals">
          <h3 className="mb-2 font-semibold">Proposals rejected by validation</h3>
          <ul className="list-disc pl-5 text-sm text-zinc-600">
            {payload.rejected.map((r, i) => (
              <li key={i}>{r}</li>
            ))}
          </ul>
        </section>
      )}
    </div>
  );
}

function DriverRow({
  driver: d,
  open,
  onToggle,
  documents,
  onOverride,
}: {
  driver: Driver;
  open: boolean;
  onToggle: () => void;
  documents: Record<string, string>;
  onOverride?: (driver: string, value: string, reason: string) => Promise<void>;
}) {
  const method = METHOD[d.method];
  const cited = uniqueCitations(d.sources).length;
  return (
    <>
      <tr className="border-b border-zinc-100 align-top">
        <td className="py-2 pr-4">
          <button onClick={onToggle} className="text-left font-medium hover:underline">
            {d.description}
          </button>
        </td>
        <td className="py-2 text-right tabular-nums">
          {formatDriverValue(d.unit, d.value)}
          {d.baseline !== null && (
            <span className="block text-xs text-zinc-500">
              was {formatDriverValue(d.unit, d.baseline)}
            </span>
          )}
          {d.target && (
            <span className="block text-xs font-medium text-emerald-800" title={d.target.rationale}>
              target {formatDriverValue(d.unit, d.target.value)} by {d.target.year}
            </span>
          )}
        </td>
        <td className="py-2 pl-4" title={method.help}>
          <Badge tone={method.tone}>{method.label}</Badge>
          {cited > 0 ? (
            <button
              onClick={onToggle}
              aria-expanded={open}
              className="ml-1 text-xs font-semibold text-brand hover:underline"
            >
              {cited} {cited === 1 ? "source" : "sources"} {open ? "▴" : "▾"}
            </button>
          ) : (
            <span className="ml-1 text-xs text-zinc-500">no source</span>
          )}
        </td>
        <td className="py-2 pl-4 text-zinc-600">{d.rationale}</td>
      </tr>
      {open && (
        <tr>
          <td colSpan={4} className="bg-zinc-50 p-4">
            <ul className="flex flex-col gap-3">
              {uniqueCitations(d.sources).map((s, i) => (
                <CitationItem key={i} citation={s} documents={documents} />
              ))}
            </ul>
            {d.overrides.length > 0 && (
              <ul aria-label="Override history" className="mt-3 text-sm text-zinc-600">
                {d.overrides.map((o, i) => (
                  <li key={i}>
                    {new Date(o.created_at).toLocaleString()}:{" "}
                    {formatDriverValue(d.unit, o.previous_value)} →{" "}
                    {formatDriverValue(d.unit, o.new_value)} ({o.reason})
                  </li>
                ))}
              </ul>
            )}
            {onOverride && <OverrideForm driver={d} onOverride={onOverride} />}
          </td>
        </tr>
      )}
    </>
  );
}

function OverrideForm({
  driver,
  onOverride,
}: {
  driver: Driver;
  onOverride: (driver: string, value: string, reason: string) => Promise<void>;
}) {
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const submit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    const value = parseDriverInput(driver.unit, String(form.get("value")));
    if (value === null) {
      setError(driver.unit === "ratio" ? "Enter a percentage, e.g. 25" : "Enter a number");
      return;
    }
    setBusy(true);
    setError(null);
    try {
      await onOverride(driver.driver, value, String(form.get("reason")));
    } catch (e) {
      setError(e instanceof Error ? e.message : "Override failed");
    } finally {
      setBusy(false);
    }
  };
  return (
    <form onSubmit={submit} className="mt-4 flex flex-wrap items-end gap-3">
      <label className="flex flex-col gap-1 text-sm">
        New value{driver.unit === "ratio" ? " (%)" : ""}
        <input
          name="value"
          required
          inputMode="decimal"
          className="w-32 rounded-md border border-zinc-300 px-2 py-1.5"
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
        Override
      </Button>
      <ErrorText error={error} />
    </form>
  );
}
