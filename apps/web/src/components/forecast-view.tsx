"use client";

import { Fragment, useState, type FormEvent } from "react";

import {
  formatAmount,
  formatDriverValue,
  formatKpi,
  formatPercent,
  humanise,
  parseDriverInput,
} from "@/lib/format";
import type {
  ForecastInput,
  ForecastOverride,
  ForecastPayload,
  ForecastPeriod,
  ForecastStatement,
} from "@/lib/types";

import { ChecksList, IssuesList } from "./checks-list";
import { Badge, Button, ErrorText, type Tone } from "./ui";

const STATEMENTS: [ForecastStatement, string][] = [
  ["income_statement", "Income statement"],
  ["balance_sheet", "Balance sheet"],
  ["cash_flow", "Cash flow"],
  ["memo", "Memo"],
];

// Totals and subtotals are shown in bold.
const TOTALS = new Set([
  "gross_profit",
  "ebitda",
  "operating_profit",
  "profit_before_tax",
  "net_income",
  "total_assets",
  "total_liabilities",
  "total_equity",
  "cash_from_operations",
  "cash_from_investing",
  "cash_from_financing",
  "closing_cash",
]);

const BUDGET_LINES = [
  "revenue",
  "gross_profit",
  "operating_costs",
  "ebitda",
  "net_income",
  "free_cash_flow",
  "cash",
  "funding_facility",
];

const ORIGIN: Record<string, { tone: Tone; label: string }> = {
  driver: { tone: "neutral", label: "driver" },
  default: { tone: "warn", label: "default" },
  override: { tone: "info", label: "override" },
  scenario: { tone: "good", label: "scenario" },
};

interface Selected {
  input: ForecastInput;
  year: string;
}

export function ForecastView({
  payload,
  onOverride,
}: {
  payload: ForecastPayload;
  onOverride?: (override: ForecastOverride) => Promise<void>;
}) {
  const [selected, setSelected] = useState<Selected | null>(null);
  const forecastYears = payload.columns.filter((c) => c.kind === "forecast");
  return (
    <div className="flex flex-col gap-8">
      <Summary payload={payload} />

      {payload.commentary.length > 0 && (
        <section aria-label="Commentary">
          <h3 className="mb-2 font-semibold">What the forecast says</h3>
          <ul className="flex list-disc flex-col gap-1 pl-5 text-sm">
            {payload.commentary.map((point, i) => (
              <li key={i}>{point}</li>
            ))}
          </ul>
          <p className="mt-2 text-xs text-zinc-500">
            Written by the model; every figure in it is inserted from the computed forecast.
          </p>
        </section>
      )}

      <div className="grid gap-4 md:grid-cols-2">
        <ChecksList checks={payload.checks} />
        <IssuesList
          issues={[
            ...payload.issues,
            ...payload.notes.map((message) => ({
              severity: "warning" as const,
              message,
              period: null,
              line: null,
            })),
          ]}
        />
      </div>

      <InputsTable
        inputs={payload.inputs}
        years={forecastYears.map((c) => c.label)}
        selected={selected}
        onSelect={setSelected}
      />
      {selected && (
        <InputEditor
          key={`${selected.input.key}-${selected.year}`}
          selected={selected}
          onOverride={onOverride}
        />
      )}

      <StatementsTable payload={payload} />
      <BudgetTable payload={payload} />
    </div>
  );
}

function Tile({ label, value, note }: { label: string; value: string; note?: string }) {
  return (
    <div className="rounded-lg border border-zinc-200 p-3 dark:border-zinc-800">
      <p className="text-xs text-zinc-500">{label}</p>
      <p className="text-lg font-semibold tabular-nums">{value}</p>
      {note && <p className="text-xs text-zinc-500">{note}</p>}
    </div>
  );
}

export function fundingMix(funding: ForecastPayload["funding"]): string {
  const equity = Number(funding.equity_raised ?? 0);
  const debt = Number(funding.peak_debt ?? 0);
  if (funding.equity_raised == null || (equity <= 0 && debt <= 0)) return "";
  if (debt <= 0) return ", as new equity";
  if (equity <= 0) return ", as debt";
  return `, ${formatAmount(equity)} as equity`;
}

function Summary({ payload }: { payload: ForecastPayload }) {
  const { columns, funding } = payload;
  const actual = columns[0];
  const last = columns[columns.length - 1];
  const years = columns.length - 1;
  const cagr =
    Number(actual.values.revenue) > 0
      ? (Number(last.values.revenue) / Number(actual.values.revenue)) ** (1 / years) - 1
      : null;
  const currency = payload.currency ? `${payload.currency} ` : "";
  return (
    <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
      <Tile
        label={`Revenue ${last.label}`}
        value={`${currency}${formatAmount(last.values.revenue)}`}
        note={cagr === null ? undefined : `${formatKpi("revenue_growth", String(cagr))} a year`}
      />
      <Tile
        label={`EBITDA ${last.label}`}
        value={`${currency}${formatAmount(last.values.ebitda)}`}
      />
      <Tile
        label="Funding needed"
        value={`${currency}${formatAmount(funding.peak_funding)}`}
        note={
          funding.peak_funding_period
            ? `peak in ${funding.peak_funding_period}${fundingMix(funding)}`
            : "none"
        }
      />
      <Tile
        label="Cash runway"
        value={
          funding.runway_months === null
            ? "Beyond the plan"
            : formatKpi("runway_months", funding.runway_months)
        }
        note={
          funding.cash_out_period
            ? `cash runs out in ${funding.cash_out_period}`
            : funding.first_funding_period
              ? `below the minimum in ${funding.first_funding_period}`
              : undefined
        }
      />
    </div>
  );
}

function InputsTable({
  inputs,
  years,
  selected,
  onSelect,
}: {
  inputs: ForecastInput[];
  years: string[];
  selected: Selected | null;
  onSelect: (s: Selected | null) => void;
}) {
  return (
    <div className="overflow-x-auto">
      <table className="w-full text-sm tabular-nums">
        <caption className="pb-2 text-left font-semibold">
          Inputs <span className="font-normal text-zinc-500">(click a value to change it)</span>
        </caption>
        <thead>
          <tr className="border-b border-zinc-200 dark:border-zinc-800">
            <th className="py-2 text-left font-medium">Input</th>
            {years.map((y) => (
              <th key={y} className="py-2 text-right font-medium">
                {y}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {inputs.map((input) => (
            <tr key={input.key} className="border-b border-zinc-100 dark:border-zinc-900">
              <td className="py-1 pr-4">
                {humanise(input.key)}
                {input.driver_method === "judgement" && (
                  <span className="ml-2">
                    <Badge tone="warn">model judgement</Badge>
                  </span>
                )}
              </td>
              {input.values.map((v) => {
                const isSelected = selected?.input.key === input.key && selected.year === v.year;
                return (
                  <td key={v.year} className="py-1 text-right">
                    <button
                      onClick={() => onSelect(isSelected ? null : { input, year: v.year })}
                      aria-label={`${humanise(input.key)} ${v.year}`}
                      className={`rounded px-1 hover:bg-zinc-100 dark:hover:bg-zinc-800 ${isSelected ? "ring-1 ring-zinc-400" : ""}`}
                    >
                      {formatDriverValue(input.unit, v.value)}
                      {v.origin !== "driver" && (
                        <span className="ml-1">
                          <Badge tone={ORIGIN[v.origin].tone}>{ORIGIN[v.origin].label}</Badge>
                        </span>
                      )}
                    </button>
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

function InputEditor({
  selected,
  onOverride,
}: {
  selected: Selected;
  onOverride?: (override: ForecastOverride) => Promise<void>;
}) {
  const { input, year } = selected;
  const current = input.values.find((v) => v.year === year)!;
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const percent = input.unit === "ratio";
  const submit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!onOverride) return;
    const form = new FormData(event.currentTarget);
    const value = parseDriverInput(input.unit, String(form.get("value")));
    if (value === null) {
      setError(percent ? "Enter a percentage, e.g. 25" : "Enter a number");
      return;
    }
    setBusy(true);
    try {
      await onOverride({
        input: input.key,
        year: form.get("scope") === "all" ? null : year,
        value,
        reason: String(form.get("reason")),
      });
    } catch (e) {
      setError(e instanceof Error ? e.message : "Override failed");
      setBusy(false);
    }
  };
  return (
    <section
      aria-label="Input detail"
      className="rounded-lg border border-zinc-200 p-4 dark:border-zinc-800"
    >
      <h3 className="font-semibold">
        {humanise(input.key)} · {year}
      </h3>
      <p className="text-sm text-zinc-600 dark:text-zinc-400">
        {input.description}. {formatDriverValue(input.unit, current.value)} · {current.origin}
        {input.driver_method && current.origin === "driver" && ` (${input.driver_method})`}
        {current.note && ` · ${current.note}`}
        {current.override && ` · by ${current.override.author}`}
      </p>
      {onOverride && (
        <form onSubmit={submit} className="mt-4 flex flex-wrap items-end gap-3">
          <label className="flex flex-col gap-1 text-sm">
            {percent ? "New value (%)" : "New value"}
            <input
              name="value"
              required
              inputMode="decimal"
              className="w-32 rounded-md border border-zinc-300 px-2 py-1.5 dark:border-zinc-700 dark:bg-zinc-900"
            />
          </label>
          <label className="flex flex-col gap-1 text-sm">
            Applies to
            <select
              name="scope"
              defaultValue="year"
              className="rounded-md border border-zinc-300 px-2 py-1.5 dark:border-zinc-700 dark:bg-zinc-900"
            >
              <option value="year">{year} only</option>
              <option value="all">Every year</option>
            </select>
          </label>
          <label className="flex flex-1 flex-col gap-1 text-sm">
            Reason
            <input
              name="reason"
              required
              minLength={3}
              className="rounded-md border border-zinc-300 px-2 py-1.5 dark:border-zinc-700 dark:bg-zinc-900"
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

function hasValue(columns: ForecastPeriod[], line: string): boolean {
  return columns.some((c) => c.values[line] !== undefined && Number(c.values[line]) !== 0);
}

function StatementsTable({ payload }: { payload: ForecastPayload }) {
  const { columns } = payload;
  return (
    <div className="overflow-x-auto">
      <table className="w-full text-sm tabular-nums">
        <caption className="pb-2 text-left font-semibold">
          Integrated statements {payload.currency && `(${payload.currency})`}
        </caption>
        <thead>
          <tr className="border-b border-zinc-200 dark:border-zinc-800">
            <th />
            {columns.map((c) => (
              <th key={c.label} className="py-2 text-right font-medium">
                {c.label}
                <span className="block text-xs font-normal text-zinc-500">
                  {c.kind === "actual" ? "actual" : "forecast"}
                </span>
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {STATEMENTS.map(([statement, title]) => {
            const lines = payload.line_order.filter(
              (l) => payload.statements[l] === statement && hasValue(columns, l),
            );
            if (lines.length === 0) return null;
            return (
              <Fragment key={statement}>
                <tr>
                  <th colSpan={columns.length + 1} className="pt-4 pb-1 text-left font-semibold">
                    {title}
                  </th>
                </tr>
                {lines.map((line) => (
                  <tr
                    key={line}
                    className={`border-b border-zinc-100 dark:border-zinc-900 ${TOTALS.has(line) ? "font-semibold" : ""}`}
                  >
                    <td className="py-1 pr-4">{humanise(line.replace(/^cf_/, ""))}</td>
                    {columns.map((c) => (
                      <td key={c.label} className="py-1 text-right">
                        {c.values[line] === undefined ? "·" : formatAmount(c.values[line])}
                      </td>
                    ))}
                  </tr>
                ))}
              </Fragment>
            );
          })}
          <tr>
            <th colSpan={columns.length + 1} className="pt-4 pb-1 text-left font-semibold">
              KPIs
            </th>
          </tr>
          {["revenue_growth", "gross_margin", "ebitda_margin", "net_margin"].map((k) => (
            <tr key={k} className="border-b border-zinc-100 dark:border-zinc-900">
              <td className="py-1 pr-4">{humanise(k)}</td>
              {columns.map((c) => {
                const v = payload.kpis[c.label]?.[k];
                return (
                  <td key={c.label} className="py-1 text-right">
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

function BudgetTable({ payload }: { payload: ForecastPayload }) {
  const { budget } = payload;
  const year = payload.columns.find((c) => c.label === budget.year);
  const lines = BUDGET_LINES.filter((l) => hasValue(budget.months, l));
  const balances = new Set(["cash", "funding_facility"]);
  return (
    <div className="overflow-x-auto">
      <table className="w-full text-sm tabular-nums">
        <caption className="pb-2 text-left font-semibold">
          Monthly budget {budget.year}
          <span className="ml-2 font-normal text-zinc-500">
            {budget.h1_revenue_share
              ? `${formatPercent(budget.h1_revenue_share)} of revenue in H1, as last year`
              : "revenue spread across the months, growing through the year"}
          </span>
        </caption>
        <thead>
          <tr className="border-b border-zinc-200 dark:border-zinc-800">
            <th />
            {budget.months.map((m) => (
              <th key={m.label} className="py-2 text-right font-medium">
                {m.label}
              </th>
            ))}
            <th className="py-2 text-right font-semibold">{budget.year}</th>
          </tr>
        </thead>
        <tbody>
          {lines.map((line) => (
            <tr key={line} className="border-b border-zinc-100 dark:border-zinc-900">
              <td className="py-1 pr-4">{humanise(line)}</td>
              {budget.months.map((m) => (
                <td key={m.label} className="py-1 pl-2 text-right">
                  {formatAmount(m.values[line] ?? "0")}
                </td>
              ))}
              <td className="py-1 pl-2 text-right font-semibold">
                {year ? formatAmount(year.values[line] ?? "0") : "·"}
                {balances.has(line) && <span className="sr-only"> at year end</span>}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
