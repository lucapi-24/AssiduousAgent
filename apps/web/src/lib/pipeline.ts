// Mirrors `agents.contracts.StageName` in the backend. Order matters.
export const PIPELINE_STAGES = [
  { id: "ingestion", label: "Document ingestion" },
  { id: "historicals", label: "3-year historicals" },
  { id: "assumptions", label: "Drivers & assumptions" },
  { id: "forecast", label: "5-year forecast" },
  { id: "scenarios", label: "Scenarios" },
  { id: "report", label: "Board report" },
] as const;

export type StageId = (typeof PIPELINE_STAGES)[number]["id"];

/** The plan's sections in the sidebar, by the stage that produces each one. */
export const PLAN_SECTIONS = [
  { id: "historicals", label: "Historicals" },
  { id: "assumptions", label: "Drivers" },
  { id: "forecast", label: "Forecast" },
  { id: "scenarios", label: "Scenarios" },
  { id: "report", label: "Board report" },
] as const satisfies readonly { id: StageId; label: string }[];
