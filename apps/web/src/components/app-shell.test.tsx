import { render, screen, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const api = vi.fn();
vi.mock("@/lib/client", () => ({ api: (...args: unknown[]) => api(...args) }));
vi.mock("next/navigation", () => ({
  useParams: () => ({ companyId: "c1" }),
  useSearchParams: () => new URLSearchParams(),
  useRouter: () => ({ replace: vi.fn() }),
}));

import { AppShell, latestPlan } from "./app-shell";

const run = (id: string, created_at: string, status = "approved") => ({
  id,
  company_id: "c1",
  status,
  current_stage: "forecast",
  created_at,
});

describe("latestPlan", () => {
  it("picks the newest plan", () => {
    const runs = [run("old", "2026-12-01T10:00:00Z"), run("new", "2026-12-14T10:00:00Z")];
    expect(latestPlan(runs as never)?.id).toBe("new");
    expect(latestPlan([])).toBeNull();
  });
});

describe("AppShell", () => {
  beforeEach(() => {
    api.mockReset();
    api.mockImplementation((path: string) => {
      if (path === "/companies")
        return Promise.resolve([
          { id: "c1", name: "Senus PLC", currency: "EUR", fiscal_year_end_month: 6 },
          { id: "c2", name: "BLK Global PLC", currency: "GBP", fiscal_year_end_month: 6 },
        ]);
      return Promise.resolve([
        run("p1", "2026-12-01T10:00:00Z"),
        run("p2", "2026-12-14T10:00:00Z", "awaiting_review"),
      ]);
    });
  });

  it("centres the frame on the company and links its plan sections to the latest plan", async () => {
    render(
      <AppShell>
        <p>content</p>
      </AppShell>,
    );
    const nav = await screen.findByRole("navigation", { name: "This plan" });
    const forecast = await within(nav).findByRole("link", { name: /Forecast/ });
    expect(forecast).toHaveAttribute("href", "/plans/p2?stage=forecast");
    expect(forecast).toHaveTextContent("Review");
    expect(within(nav).getByRole("link", { name: "Overview" })).toHaveAttribute(
      "aria-current",
      "page",
    );
    expect(screen.getAllByText("Senus PLC").length).toBeGreaterThan(0);
    expect(screen.getByRole("link", { name: "BLK Global PLC" })).toHaveAttribute(
      "href",
      "/companies/c2",
    );
    expect(screen.getByText("content")).toBeInTheDocument();
  });
});
