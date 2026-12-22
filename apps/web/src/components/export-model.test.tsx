import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { PlanRunDetail, RunStatus, StageId } from "@/lib/types";

import { ExportModel } from "./export-model";

function run(statuses: Partial<Record<StageId, RunStatus>>): PlanRunDetail {
  return {
    id: "plan-1",
    company_id: "company-1",
    status: "awaiting_review",
    current_stage: "forecast",
    version: 1,
    created_at: "2026-12-22T10:00:00Z",
    stages: Object.entries(statuses)
      .filter(([, status]) => status)
      .map(([stage, status]) => ({
      id: stage,
      stage: stage as StageId,
      attempt: 1,
      status,
      output: null,
      checks: null,
      error: null,
      started_at: null,
      finished_at: null,
      approved_at: null,
    })),
  };
}

const APPROVED = {
  historicals: "approved",
  assumptions: "approved",
  forecast: "approved",
  scenarios: "approved",
} as const;

afterEach(() => vi.unstubAllGlobals());

describe("ExportModel", () => {
  it.each([
    ["not run", { ...APPROVED, scenarios: undefined }],
    ["awaiting review", { ...APPROVED, scenarios: "awaiting_review" as const }],
    ["out of date", { ...APPROVED, forecast: "awaiting_review" as const, scenarios: "stale" as const }],
  ])("stays closed while the scenarios are %s", (_, statuses) => {
    render(<ExportModel run={run(statuses)} />);
    expect(screen.getByRole("button", { name: "Export to Excel" })).toBeDisabled();
    expect(screen.getByText("Available once the scenarios are approved")).toBeInTheDocument();
  });

  it("downloads the workbook under the name the API gives", async () => {
    const fetched = vi.fn().mockResolvedValue(
      new Response("xlsx", {
        headers: { "content-disposition": 'attachment; filename="senus-financial-model.xlsx"' },
      }),
    );
    vi.stubGlobal("fetch", fetched);
    URL.createObjectURL = vi.fn(() => "blob:model");
    let saved = "";
    const click = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(function (
      this: HTMLAnchorElement,
    ) {
      saved = this.download;
    });
    render(<ExportModel run={run({ ...APPROVED, report: "awaiting_review" })} />);
    expect(screen.getByText("Three cases, live formulas")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Export to Excel" }));
    await vi.waitFor(() => expect(saved).toBe("senus-financial-model.xlsx"));
    expect(fetched.mock.calls[0][0]).toBe("/api/backend/plan-runs/plan-1/model/download");
    click.mockRestore();
  });

  it("says why an export was refused", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(Response.json({ detail: "Run the forecast again" }, { status: 409 })),
    );
    render(<ExportModel run={run(APPROVED)} />);
    fireEvent.click(screen.getByRole("button", { name: "Export to Excel" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Run the forecast again");
  });
});
