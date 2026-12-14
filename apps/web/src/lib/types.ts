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
  rationale: string;
  sources: Citation[];
  overrides: DriverOverride[];
}
