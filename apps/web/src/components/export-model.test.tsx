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
    stages: Object.entries(statuses).map(([stage, status]) => ({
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

afterEach(() => vi.unstubAllGlobals());

describe("ExportModel", () => {
  it("waits for an up-to-date forecast", () => {
    render(<ExportModel run={run({ historicals: "approved", forecast: "stale" })} />);
    expect(screen.getByRole("button", { name: "Export to Excel" })).toBeDisabled();
    expect(screen.getByText("Available once the forecast has run")).toBeInTheDocument();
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
    render(<ExportModel run={run({ forecast: "approved", scenarios: "approved" })} />);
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
    render(<ExportModel run={run({ forecast: "awaiting_review" })} />);
    fireEvent.click(screen.getByRole("button", { name: "Export to Excel" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Run the forecast again");
  });
});
