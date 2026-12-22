import type { Driver } from "./types";

const integer = new Intl.NumberFormat("en-GB", { maximumFractionDigits: 0 });
const oneDecimal = new Intl.NumberFormat("en-GB", {
  minimumFractionDigits: 1,
  maximumFractionDigits: 1,
});

/** Accounting style: negatives in brackets, as in the source statements. */
export function formatAmount(value: string | number): string {
  const n = Number(value);
  if (!Number.isFinite(n)) return "–";
  const text = integer.format(Math.abs(n));
  return n < 0 ? `(${text})` : text;
}

export function formatPercent(ratio: string | number): string {
  const n = Number(ratio);
  return Number.isFinite(n) ? `${oneDecimal.format(n * 100)}%` : "–";
}

/** A driver value in the unit a person reads: ratios as percent, days and counts as integers. */
export function formatDriverValue(unit: Driver["unit"], value: string): string {
  if (unit === "ratio") return formatPercent(value);
  if (unit === "days") return `${integer.format(Number(value))} days`;
  return integer.format(Number(value));
}

/**
 * Parse what a person typed into the value the API expects (ratios as fractions).
 * Returns null for anything that is not a plain number.
 */
export function parseDriverInput(unit: Driver["unit"], input: string): string | null {
  const cleaned = input.replace(/[%,\s]/g, "");
  if (!/^-?\d+(\.\d+)?$/.test(cleaned)) return null;
  if (unit !== "ratio") return cleaned;
  return String(Number(cleaned) / 100);
}

/** "cash_from_operations" → "Cash from operations". */
/** What a person whose work is queued needs to know: that it is safe, and how long the line is. */
export function waitingText(jobsAhead: number | null | undefined): string {
  if (!jobsAhead) return "Next in line";
  return `Waiting: ${jobsAhead} job${jobsAhead > 1 ? "s" : ""} ahead`;
}

export function humanise(key: string): string {
  const text = key.replace(/_/g, " ");
  return text.charAt(0).toUpperCase() + text.slice(1);
}

const KPI_RATIOS = new Set([
  "revenue_growth",
  "gross_margin",
  "opex_growth",
  "opex_to_revenue",
  "ebitda_margin",
  "operating_margin",
  "net_margin",
  "effective_tax_rate",
  "investment_to_revenue",
  "da_to_fixed_assets",
]);

export function formatKpi(key: string, value: string): string {
  if (KPI_RATIOS.has(key)) return formatPercent(value);
  if (key.endsWith("_days")) return `${integer.format(Number(value))} days`;
  if (key === "runway_months") return `${oneDecimal.format(Number(value))} months`;
  return formatAmount(value);
}
