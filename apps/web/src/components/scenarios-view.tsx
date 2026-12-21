"use client";

import { useState } from "react";

import { formatAmount, formatKpi, formatPercent } from "@/lib/format";
import type {
  ForecastOverride,
  ScenarioCase,
  ScenarioName,
  ScenarioOverride,
  ScenarioSummary,
  ScenariosPayload,
} from "@/lib/types";

import { ChecksList, IssuesList } from "./checks-list";
import { ForecastView } from "./forecast-view";
import { Muted } from "./ui";

type Row = [label: string, value: (s: ScenarioSummary, currency: string) => string];

const never = (period: string | null) => period ?? "not within the plan";

const ROWS: Row[] = [
  ["Revenue", (s, c) => `${c}${formatAmount(s.revenue)}`],
  ["EBITDA", (s, c) => `${c}${formatAmount(s.ebitda)}`],
  ["EBITDA margin", (s) => (s.ebitda_margin === null ? "·" : formatPercent(s.ebitda_margin))],
  ["Net income", (s, c) => `${c}${formatAmount(s.net_income)}`],
  ["Equity at year end", (s, c) => `${c}${formatAmount(s.total_equity)}`],
  ["EBITDA positive in", (s) => never(s.ebitda_positive_in)],
  ["Funding needed (peak)", (s, c) => `${c}${formatAmount(s.peak_funding)}`],
  ["of which new equity", (s, c) => `${c}${formatAmount(s.equity_raised)}`],
  ["Debt drawn (peak)", (s, c) => `${c}${formatAmount(s.peak_debt)}`],
  ["Cash below the minimum in", (s) => never(s.first_funding_period)],
  ["Cash runs out in", (s) => never(s.cash_out_period)],
  [
    "Cash runway",
    (s) =>
      s.runway_months === null ? "Beyond the plan" : formatKpi("runway_months", s.runway_months),
  ],
];

export function ScenariosView({
  payload,
  onOverride,
}: {
  payload: ScenariosPayload;
  onOverride?: (override: ScenarioOverride) => Promise<void>;
}) {
  const [selected, setSelected] = useState<ScenarioName>("base");
  const shown = payload.scenarios.find((s) => s.name === selected) ?? payload.scenarios[0];
  const currency = payload.currency ? `${payload.currency} ` : "";
  const override =
    onOverride && shown.name !== "base"
      ? (o: ForecastOverride) =>
          onOverride({ ...o, scenario: shown.name as ScenarioOverride["scenario"] })
      : undefined;
  return (
    <div className="flex flex-col gap-8">
      <div className="sticky top-0 z-20 -mx-2 -mb-4 flex justify-center px-2 py-2">
        <CaseTabs
          scenarios={payload.scenarios}
          currency={currency}
          selected={selected}
          onSelect={setSelected}
        />
      </div>
      <Comparison payload={payload} currency={currency} selected={selected} />

      {payload.commentary.length > 0 && (
        <section aria-label="Scenario commentary">
          <h3 className="mb-2 font-semibold">How the cases differ</h3>
          <ul className="flex list-disc flex-col gap-1 pl-5 text-sm">
            {payload.commentary.map((point, i) => (
              <li key={i}>{point}</li>
            ))}
          </ul>
          <p className="mt-2 text-xs text-zinc-500">
            Written by the model; every figure in it is inserted from the computed cases.
          </p>
        </section>
      )}

      <Assumptions scenarios={payload.scenarios} />

      <div className="flex flex-col gap-3">
        <ChecksList checks={payload.checks} />
        <IssuesList
          issues={[
            ...payload.warnings.map((message) => ({
              severity: "warning" as const,
              message,
              period: null,
              line: null,
            })),
          ]}
        />
      </div>

      <section aria-label={`${shown.label} case`} className="flex flex-col gap-4">
        <h3 className="border-t border-zinc-200 pt-6 text-lg font-semibold">
          {shown.label} case in detail
        </h3>
        {shown.name === "base" ? (
          <Muted>The base case is the approved 5-year forecast; change it in that tab.</Muted>
        ) : (
          onOverride && (
            <Muted>
              Click an input to change it for the {shown.label.toLowerCase()} case only.
            </Muted>
          )
        )}
        <ForecastView key={shown.name} payload={shown.forecast} onOverride={override} />
      </section>
    </div>
  );
}

/** Floats over the page, so the case can be switched while reading its detail. */
function CaseTabs({
  scenarios,
  currency,
  selected,
  onSelect,
}: {
  scenarios: ScenarioCase[];
  currency: string;
  selected: ScenarioName;
  onSelect: (name: ScenarioName) => void;
}) {
  return (
    <div
      role="tablist"
      aria-label="Case shown in detail"
      className="inline-flex gap-1 rounded-xl border border-zinc-200 bg-white/95 p-1 text-sm shadow-md backdrop-blur"
    >
      {scenarios.map((s) => {
        const active = selected === s.name;
        return (
          <button
            key={s.name}
            role="tab"
            aria-selected={active}
            onClick={() => onSelect(s.name)}
            className={`flex flex-col items-center rounded-lg px-4 py-1.5 leading-tight transition-colors ${
              active ? "bg-zinc-900 text-white" : "text-zinc-700 hover:bg-zinc-100"
            }`}
          >
            <span className="font-semibold">{s.label}</span>
            <span className={`text-xs tabular-nums ${active ? "text-zinc-300" : "text-zinc-500"}`}>
              Funding {currency}
              {formatAmount(s.summary.peak_funding)}
            </span>
          </button>
        );
      })}
    </div>
  );
}

function Comparison({
  payload,
  currency,
  selected,
}: {
  payload: ScenariosPayload;
  currency: string;
  selected: ScenarioName;
}) {
  const lastYear = payload.scenarios[0]?.summary.last_year;
  const cell = (name: ScenarioName) =>
    selected === name ? "bg-sky-50 font-semibold text-zinc-900" : "text-zinc-600";
  return (
    <div className="overflow-x-auto">
      <table className="w-full text-sm tabular-nums">
        <caption className="pb-2 text-left font-semibold">
          Scenarios{" "}
          <span className="font-normal text-zinc-500">
            ({lastYear} figures for all three cases; the highlighted one is shown in detail below)
          </span>
        </caption>
        <thead>
          <tr className="border-b border-zinc-200">
            <th />
            {payload.scenarios.map((s) => (
              <th
                key={s.name}
                scope="col"
                aria-current={selected === s.name ? "true" : undefined}
                className={`px-3 py-2 text-right font-medium ${cell(s.name)}`}
              >
                {s.label}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {ROWS.map(([label, value]) => (
            <tr key={label} className="border-b border-zinc-100">
              <td className="py-1 pr-4">{label}</td>
              {payload.scenarios.map((s) => (
                <td key={s.name} className={`px-3 py-1 text-right ${cell(s.name)}`}>
                  {value(s.summary, currency)}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function Assumptions({ scenarios }: { scenarios: ScenarioCase[] }) {
  const cases = scenarios.filter((s) => s.adjustments.length > 0);
  if (cases.length === 0) return null;
  return (
    <section aria-label="Scenario assumptions" className="grid gap-4 md:grid-cols-2">
      {cases.map((s) => (
        <div key={s.name} className="rounded-lg border border-zinc-200 p-4">
          <h3 className="font-semibold">{s.label} assumptions</h3>
          <ul className="mt-2 flex list-disc flex-col gap-1 pl-5 text-sm">
            {s.adjustments.map((a) => (
              <li key={a.input}>{a.note.replace(/^\w+: /, "")}</li>
            ))}
          </ul>
          <p className="mt-2 text-xs text-zinc-500">
            Stated changes to the base drivers in every year; a person&apos;s override for this case
            wins over them.
          </p>
        </div>
      ))}
    </section>
  );
}
