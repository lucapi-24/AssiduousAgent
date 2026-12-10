// Mirrors `agents.contracts.StageName` in the backend. Order matters.
export const PIPELINE_STAGES = [
  { id: "ingestion", label: "Document ingestion" },
  { id: "assumptions", label: "Drivers & assumptions" },
  { id: "historicals", label: "3-year historicals" },
  { id: "forecast", label: "5-year forecast" },
  { id: "scenarios", label: "Scenarios" },
  { id: "report", label: "Board report" },
] as const;

export type StageId = (typeof PIPELINE_STAGES)[number]["id"];
