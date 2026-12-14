import { fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import type { HistoricalsPayload } from "@/lib/types";

import { HistoricalsView } from "./historicals-view";

const DOC = "doc-1";
const payload: HistoricalsPayload = {
  currency: "EUR",
  line_order: ["revenue", "other_liabilities"],
  years: [
    {
      label: "FY2026",
      end: "2026-06-30",
      complete: true,
      lines: [
        {
          line: "revenue",
          statement: "income_statement",
          amount: "998002",
          origin: "reported",
          sources: ["f1"],
          note: "",
        },
        {
          line: "other_liabilities",
          statement: "balance_sheet",
          amount: "99",
          origin: "plug",
          sources: [],
          note: "closes total_liabilities to the reported total",
        },
      ],
    },
  ],
  checks: [
    { name: "balance_sheet_balances", passed: true, detail: "ok" },
    { name: "cash_reconciles", passed: false, detail: "FY2026: closing 1 vs 2" },
  ],
  issues: [{ severity: "warning", message: "plug shown", period: "FY2026", line: null }],
  kpis: { FY2026: { gross_margin: "0.82" } },
  sources: {
    f1: {
      document_id: DOC,
      page: 11,
      quote: "Turnover 998,002",
      label: "Turnover",
      verification: "verified_ocr",
    },
  },
};

describe("HistoricalsView", () => {
  it("shows statements, plugs, failed checks and KPIs", () => {
    render(<HistoricalsView payload={payload} documents={{ [DOC]: "ar.pdf" }} />);
    expect(screen.getByText("Income statement")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Other liabilities FY2026" })).toHaveTextContent(
      "plug",
    );
    expect(screen.getByText("1/2 checks passed")).toBeInTheDocument();
    expect(within(screen.getByRole("list", { name: "Failed checks" })).getByText(/closing 1/));
    expect(screen.getByText("82.0%")).toBeInTheDocument();
  });

  it("shows where a number came from and sends an override with its reason", async () => {
    const onOverride = vi.fn().mockResolvedValue(undefined);
    render(
      <HistoricalsView payload={payload} documents={{ [DOC]: "ar.pdf" }} onOverride={onOverride} />,
    );
    fireEvent.click(screen.getByRole("button", { name: "Revenue FY2026" }));
    const detail = screen.getByRole("region", { name: "Line detail" });
    expect(within(detail).getByText("ar.pdf")).toBeInTheDocument();
    expect(within(detail).getByText("Turnover 998,002")).toBeInTheDocument();

    fireEvent.change(within(detail).getByLabelText("New value"), { target: { value: "1,000,000" } });
    fireEvent.change(within(detail).getByLabelText("Reason"), { target: { value: "restated" } });
    fireEvent.click(within(detail).getByRole("button", { name: "Override and rebuild" }));
    await vi.waitFor(() =>
      expect(onOverride).toHaveBeenCalledWith({
        line: "revenue",
        period_end: "2026-06-30",
        value: "1000000",
        reason: "restated",
      }),
    );
  });
});
