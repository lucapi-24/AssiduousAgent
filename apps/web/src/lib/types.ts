// Shapes returned by the API (apps/api/src/assiduous_api/api/schemas.py). Decimals are strings.

import type { StageId } from "./pipeline";

export type { StageId };

export type RunStatus =
  | "pending"
  | "running"
  | "awaiting_review"
  | "approved"
  | "failed"
  | "cancelled"
  | "stale";

export type DocumentStatus = "uploaded" | "processing" | "processed" | "discarded" | "failed";

export interface Company {
  id: string;
  name: string;
  currency: string;
  fiscal_year_end_month: number;
}

export interface DocumentOut {
  id: string;
  company_id: string;
  filename: string;
  size_bytes: number;
  status: DocumentStatus;
  page_count: number | null;
  document_type: string | null;
  error: string | null;
  created_at: string;
  processed_at: string | null;
  archived_at?: string | null; // set aside: plans no longer read it
  extraction_version?: string | null;
  jobs_ahead?: number | null; // while it waits: how many jobs, of anybody, go first
  extraction_outdated?: boolean; // processed with an earlier extraction: can be reprocessed
}

export interface AgentEvent {
  id: number;
  type: string;
  payload: Record<string, unknown>;
  created_at: string;
}

export interface Citation {
  document_id: string;
  page: number | null;
  quote: string;
}

export interface SourceRef extends Citation {
  label: string;
  verification: string;
}

export interface Check {
  name: string;
  passed: boolean;
  difference?: string;
  detail: string;
}

export type Origin = "reported" | "derived" | "computed" | "plug" | "override";

export interface HistoricalLine {
  line: string;
  statement: "income_statement" | "balance_sheet" | "cash_flow" | "operating";
  amount: string;
  origin: Origin;
  sources: string[];
  note: string;
}

export interface HistoricalYear {
  label: string;
  end: string;
  complete: boolean;
  lines: HistoricalLine[];
}

export interface Issue {
  severity: "info" | "warning" | "error";
  message: string;
  period: string | null;
  line: string | null;
}

export interface HistoricalsPayload {
  currency: string | null;
  line_order: string[];
  years: HistoricalYear[];
  checks: Check[];
  issues: Issue[];
  kpis: Record<string, Record<string, string>>;
  sources: Record<string, SourceRef>;
}

export interface Risk {
  text: string;
  sources: string[];
}

export interface AssumptionsPayload {
  risks: Risk[];
  rejected: string[];
  sources: Record<string, SourceRef>;
  checks: Check[];
}

export interface StageOutput<P> {
  stage: StageId;
  payload: P;
  citations: Citation[];
  warnings: string[];
}

export interface StageRun {
  id: string;
  stage: StageId;
  attempt: number;
  status: RunStatus;
  output: StageOutput<unknown> | null;
  checks: Check[] | null;
  error: string | null;
  started_at: string | null;
  finished_at: string | null;
  approved_at: string | null;
}

export interface PlanRun {
  id: string;
  company_id: string;
  status: RunStatus;
  current_stage: StageId;
  created_at: string;
  archived_at?: string | null; // hidden from the company's plans, can be restored
  version: number; // goes up with every change; sent back as seen_version when changing the plan
  jobs_ahead?: number | null; // while its stage waits: how many jobs, of anybody, go first
}

export interface PlanRunDetail extends PlanRun {
  stages: StageRun[];
}

export type DriverMethod = "historical" | "document" | "judgement" | "override";

export interface DriverOverride {
  previous_value: string;
  new_value: string;
  reason: string;
  user_id: string | null;
  created_at: string;
}

export interface Driver {
  driver: string;
  description: string;
  value: string;
  unit: "ratio" | "days" | "amount" | "count";
  method: DriverMethod;
  baseline: string | null;
  // A cited management target the base case climbs to; absent before targets were stored.
  target?: { value: string; year: string; rationale: string } | null;
  rationale: string;
  sources: Citation[];
  overrides: DriverOverride[];
}

export type ForecastStatement = "income_statement" | "balance_sheet" | "cash_flow" | "memo";

export interface ForecastPeriod {
  label: string;
  kind: "actual" | "forecast" | "budget";
  start: string;
  end: string;
  values: Record<string, string>;
}

export type InputOrigin = "driver" | "ramp" | "default" | "override" | "scenario";

export interface ForecastInputValue {
  year: string;
  value: string;
  origin: InputOrigin;
  note: string;
  override: { reason: string; author: string } | null;
}

export interface ForecastInput {
  key: string;
  description: string;
  unit: Driver["unit"];
  driver_method: DriverMethod | null;
  values: ForecastInputValue[];
}

export interface FundingSummary {
  lowest_unfunded_cash: string;
  lowest_unfunded_cash_period: string;
  peak_funding: string;
  peak_funding_period: string | null;
  first_funding_period: string | null;
  cash_out_period?: string | null; // absent in forecasts stored before it was added
  equity_raised?: string | null; // absent in forecasts stored before equity funding
  peak_debt?: string | null;
  runway_months: string | null;
}

export interface ForecastPayload {
  currency: string | null;
  line_order: string[];
  statements: Record<string, ForecastStatement>;
  columns: ForecastPeriod[];
  kpis: Record<string, Record<string, string>>;
  budget: {
    year: string;
    months: ForecastPeriod[];
    h1_revenue_share: string | null;
    h1_source: string | null;
  };
  inputs: ForecastInput[];
  funding: FundingSummary;
  checks: Check[];
  issues: Issue[];
  notes: string[];
  commentary: string[];
  rejected_commentary: string[];
  sources: Record<string, SourceRef>;
}

export interface ForecastOverride {
  input: string;
  year: string | null;
  value: string;
  reason: string;
}

export type ScenarioName = "base" | "upside" | "downside";

export interface ScenarioSummary {
  last_year: string;
  revenue: string;
  ebitda: string;
  ebitda_margin: string | null;
  net_income: string;
  closing_cash: string;
  total_equity: string;
  peak_funding: string;
  peak_funding_period: string | null;
  equity_raised: string;
  peak_debt: string;
  first_funding_period: string | null;
  cash_out_period: string | null;
  runway_months: string | null;
  ebitda_positive_in: string | null;
  free_cash_flow_positive_in: string | null;
}

export interface ScenarioCase {
  name: ScenarioName;
  label: string;
  adjustments: { input: string; delta: string; note: string }[];
  summary: ScenarioSummary;
  forecast: ForecastPayload;
}

export interface ScenariosPayload {
  currency: string | null;
  scenarios: ScenarioCase[];
  ordering: { metric: string; passed: boolean; detail: string }[];
  checks: Check[];
  notes: string[];
  warnings: string[];
  commentary: string[];
  rejected_commentary: string[];
  sources: Record<string, SourceRef>;
}

export interface ScenarioOverride extends ForecastOverride {
  scenario: Exclude<ScenarioName, "base">;
}

// Board report (agents.report.spec.Deck and the report stage payload).
export type ReportSection = "headline" | "summary" | "funding" | "risks";
export type NarrativeOrigin = "model" | "code" | "edited";

export interface DeckTile {
  label: string;
  value: string;
  note: string;
  tone: "neutral" | "good" | "bad";
}

export interface DeckTable {
  columns: string[];
  rows: { label: string; cells: string[]; bold: boolean }[];
  first_forecast_column: number | null;
  unit_note: string;
  column_weights: number[] | null;
  right_aligned: boolean | null;
}

export interface DeckChart {
  kind: "columns" | "lines";
  title: string;
  categories: string[];
  series: { name: string; values: (number | null)[] }[];
  number_format: string;
  unit_note: string;
}

export interface DeckSlide {
  title: string;
  takeaway: string;
  tiles: DeckTile[];
  table: DeckTable | null;
  chart: DeckChart | null;
  bullets: string[];
  bullets_title: string;
  footnote: string;
  layout: "stacked" | "side_by_side";
}

export interface Deck {
  company: string;
  title: string;
  subtitle: string;
  currency: string | null;
  prepared_on: string;
  slides: DeckSlide[];
}

export interface ReportNarrative {
  headline: string;
  summary: string[];
  funding: string[];
  risks: string[];
  origins: Record<ReportSection, NarrativeOrigin>;
  edited_by: string | null;
}

export interface ReportPayload {
  deck: Deck;
  narrative: ReportNarrative;
  checks: Check[];
  notes: string[];
  rejected_commentary: string[];
}

export type NarrativeEdit = Partial<{
  headline: string;
  summary: string[];
  funding: string[];
  risks: string[];
}>;
