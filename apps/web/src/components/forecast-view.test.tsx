import { fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import type { ForecastPayload, ForecastPeriod } from "@/lib/types";

import { ForecastView } from "./forecast-view";

function period(label: string, kind: ForecastPeriod["kind"], revenue: number): ForecastPeriod {
  return {
    label,
    kind,
    start: "2026-07-01",
    end: "2027-06-30",
    values: {
      revenue: String(revenue),
      ebitda: String(-revenue / 2),
      net_income: String(-revenue / 2),
      cash: "0",
      funding_facility: "1000",
    },
  };
}

const years = ["FY2027", "FY2028"];
const payload: ForecastPayload = {
  currency: "EUR",
  line_order: ["revenue", "ebitda", "net_income", "cash", "funding_facility"],
  statements: {
    revenue: "income_statement",
    ebitda: "income_statement",
    net_income: "income_statement",
    cash: "balance_sheet",
    funding_facility: "balance_sheet",
  },
  columns: [
    period("FY2026", "actual", 1000),
    period("FY2027", "forecast", 1210),
    period("FY2028", "forecast", 1440),
  ],
  kpis: { FY2027: { revenue_growth: "0.21" } },
  budget: {
    year: "FY2027",
    months: [period("Jul 2026", "budget", 100), period("Aug 2026", "budget", 110)],
    h1_revenue_share: null,
    h1_source: null,
  },
  inputs: [
    {
      key: "revenue_growth",
      description: "Annual revenue growth",
      unit: "ratio",
      driver_method: "judgement",
      values: years.map((year) => ({
        year,
        value: "0.2",
        origin: "driver",
        note: "",
        override: null,
      })),
    },
    {
      key: "creditor_days",
      description: "Trade payables in days of costs",
      unit: "days",
      driver_method: null,
      values: years.map((year) => ({
        year,
        value: "0",
        origin: "default",
        note: "No driver or FY2026 data: no payables",
        override: null,
      })),
    },
  ],
  funding: {
    lowest_unfunded_cash: "-1000",
    lowest_unfunded_cash_period: "FY2028",
    peak_funding: "545623.4",
    peak_funding_period: "FY2028",
    first_funding_period: "Dec 2026",
    cash_out_period: "Jan 2027",
    runway_months: "6.1",
  },
  checks: [{ name: "balance_sheet_balances", passed: true, detail: "FY2027" }],
  issues: [],
  notes: [],
  commentary: ["Revenue reaches €1.44m in FY2028."],
  rejected_commentary: [],
  sources: {},
};

describe("ForecastView", () => {
  it("summarises funding, runway and the commentary", () => {
    render(<ForecastView payload={payload} />);
    expect(screen.getByText("EUR 545,623")).toBeInTheDocument();
    expect(screen.getByText("6.1 months")).toBeInTheDocument();
    expect(screen.getByText("cash runs out in Jan 2027")).toBeInTheDocument();
    expect(screen.getByText("Revenue reaches €1.44m in FY2028.")).toBeInTheDocument();
    expect(screen.getByText("model judgement")).toBeInTheDocument();
    expect(screen.getByText("default")).toBeInTheDocument();
    // One value for every year is shown once.
    expect(screen.getByRole("button", { name: "Creditor days every year" })).toHaveTextContent(
      "0 days every year",
    );
    const budget = screen.getByText(/Monthly budget FY2027/).closest("table")!;
    expect(within(budget).getByText("Jul 2026")).toBeInTheDocument();
  });

  it("overrides an input for every year, converting percent to a fraction", async () => {
    const onOverride = vi.fn().mockResolvedValue(undefined);
    render(<ForecastView payload={payload} onOverride={onOverride} />);
    fireEvent.click(screen.getByRole("button", { name: "Revenue growth every year" }));
    expect(screen.getByLabelText("Applies to")).toHaveValue("all");
    fireEvent.change(screen.getByLabelText("New value (%)"), { target: { value: "35" } });
    fireEvent.change(screen.getByLabelText("Reason"), { target: { value: "2030 target" } });
    fireEvent.click(screen.getByRole("button", { name: "Override and rebuild" }));
    await vi.waitFor(() =>
      expect(onOverride).toHaveBeenCalledWith({
        input: "revenue_growth",
        year: null,
        value: "0.35",
        reason: "2030 target",
      }),
    );
  });

  it("shows a climb to a target year by year, shaded", () => {
    const ramp: ForecastPayload = {
      ...payload,
      inputs: [
        {
          ...payload.inputs[0],
          driver_method: "historical",
          values: [
            { year: "FY2027", value: "0.275", origin: "ramp", note: "Climbs", override: null },
            { year: "FY2028", value: "0.35", origin: "ramp", note: "Climbs", override: null },
          ],
        },
      ],
    };
    render(<ForecastView payload={ramp} />);
    expect(screen.getByText("climbs to target")).toBeInTheDocument();
    const cell = screen.getByRole("button", { name: "Revenue growth FY2028" });
    expect(cell).toHaveTextContent("35");
    expect(cell.closest("td")).toHaveClass("bg-emerald-50");
  });
});
