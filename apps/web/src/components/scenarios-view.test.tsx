import { fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import type { ForecastPayload, ScenarioCase, ScenariosPayload } from "@/lib/types";

import { ScenariosView } from "./scenarios-view";

const years = ["FY2027", "FY2028"];

function forecast(revenue: number, peak: string): ForecastPayload {
  const column = (label: string, kind: "actual" | "forecast", value: number) => ({
    label,
    kind,
    start: "2026-07-01",
    end: "2027-06-30",
    values: { revenue: String(value), ebitda: "-100" },
  });
  return {
    currency: "EUR",
    line_order: ["revenue", "ebitda"],
    statements: { revenue: "income_statement", ebitda: "income_statement" },
    columns: [column("FY2026", "actual", 1000), column("FY2027", "forecast", revenue)],
    kpis: {},
    budget: { year: "FY2027", months: [], h1_revenue_share: null, h1_source: null },
    inputs: [
      {
        key: "revenue_growth",
        description: "Annual revenue growth",
        unit: "ratio",
        driver_method: "historical",
        values: years.map((year) => ({
          year,
          value: "0.3",
          origin: "scenario",
          note: "Upside: revenue grows 10 pp faster",
          override: null,
        })),
      },
    ],
    funding: {
      lowest_unfunded_cash: "-1",
      lowest_unfunded_cash_period: "FY2028",
      peak_funding: peak,
      peak_funding_period: "FY2028",
      first_funding_period: "Jul 2026",
      cash_out_period: "Aug 2026",
      equity_raised: peak,
      peak_debt: "0",
      runway_months: "1.5",
    },
    checks: [],
    issues: [],
    notes: [],
    commentary: [],
    rejected_commentary: [],
    sources: {},
  };
}

function scenario(name: ScenarioCase["name"], label: string, peak: string): ScenarioCase {
  return {
    name,
    label,
    adjustments:
      name === "base"
        ? []
        : [{ input: "revenue_growth", delta: "0.1", note: `${label}: revenue grows 10 pp faster` }],
    summary: {
      last_year: "FY2031",
      revenue: "7578578",
      ebitda: "493325",
      ebitda_margin: "0.065",
      net_income: "-338812",
      closing_cash: "155093",
      total_equity: "1000",
      peak_funding: peak,
      peak_funding_period: "FY2031",
      equity_raised: peak,
      peak_debt: "0",
      first_funding_period: "Jul 2026",
      cash_out_period: "Aug 2026",
      runway_months: "1.5",
      ebitda_positive_in: name === "downside" ? null : "FY2031",
      free_cash_flow_positive_in: null,
    },
    forecast: forecast(1500, peak),
  };
}

const payload: ScenariosPayload = {
  currency: "EUR",
  scenarios: [
    scenario("base", "Base", "6697577"),
    scenario("upside", "Upside", "4000000"),
    scenario("downside", "Downside", "9000000"),
  ],
  ordering: [],
  checks: [{ name: "base_statements_tie", passed: true, detail: "Base: 20/20 checks pass" }],
  notes: [],
  warnings: [],
  commentary: ["The downside needs up to €9.00m of funding."],
  rejected_commentary: [],
  sources: {},
};

describe("ScenariosView", () => {
  it("compares the cases side by side", () => {
    render(<ScenariosView payload={payload} />);
    const table = screen.getByText(/^Scenarios/).closest("table")!;
    const row = within(table).getByText("Funding needed (peak)").closest("tr")!;
    expect(within(row).getByText("EUR 6,697,577")).toBeInTheDocument();
    expect(within(row).getByText("EUR 9,000,000")).toBeInTheDocument();
    const positive = within(table).getByText("EBITDA positive in").closest("tr")!;
    expect(within(positive).getByText("not within the plan")).toBeInTheDocument();
    expect(screen.getByText("The downside needs up to €9.00m of funding.")).toBeInTheDocument();
    expect(screen.getByText("Upside assumptions")).toBeInTheDocument();
    expect(screen.getByText(/change it in that tab/)).toBeInTheDocument();
  });

  it("overrides an input of the selected case only", async () => {
    const onOverride = vi.fn().mockResolvedValue(undefined);
    render(<ScenariosView payload={payload} onOverride={onOverride} />);
    fireEvent.click(screen.getAllByRole("tab", { name: "Downside" })[0]);
    expect(screen.getByText("Downside case in detail")).toBeInTheDocument();
    for (const tab of screen.getAllByRole("tab", { name: "Downside" })) {
      expect(tab).toHaveAttribute("aria-selected", "true");
    }
    expect(screen.getByRole("columnheader", { name: "Downside" })).toHaveAttribute(
      "aria-current",
      "true",
    );
    fireEvent.click(screen.getByRole("button", { name: "Revenue growth every year" }));
    fireEvent.change(screen.getByLabelText("Applies to"), { target: { value: "year" } });
    fireEvent.change(screen.getByLabelText("New value (%)"), { target: { value: "5" } });
    fireEvent.change(screen.getByLabelText("Reason"), { target: { value: "lost contract" } });
    fireEvent.click(screen.getByRole("button", { name: "Override and rebuild" }));
    await vi.waitFor(() =>
      expect(onOverride).toHaveBeenCalledWith({
        scenario: "downside",
        input: "revenue_growth",
        year: "FY2027",
        value: "0.05",
        reason: "lost contract",
      }),
    );
  });
});
