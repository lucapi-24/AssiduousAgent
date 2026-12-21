import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import type { Driver } from "@/lib/types";

import { DriversView } from "./drivers-view";

const drivers: Driver[] = [
  {
    driver: "investment_to_revenue",
    description: "Capex and capitalised development / revenue",
    value: "0.05",
    unit: "ratio",
    method: "judgement",
    baseline: "2.6002",
    rationale: "FY2026 includes the Loamin acquisition",
    sources: [
      { document_id: "d", page: 4, quote: "acquisition of Loamin Limited" },
      { document_id: "d", page: 4, quote: "acquisition of Loamin Limited " }, // cited twice
    ],
    overrides: [],
  },
];

describe("DriversView", () => {
  it("marks model judgement and keeps the baseline visible", () => {
    render(<DriversView drivers={drivers} payload={null} documents={{ d: "ar.pdf" }} />);
    expect(screen.getByText("model judgement")).toBeInTheDocument();
    expect(screen.getByText("5.0%")).toBeInTheDocument();
    expect(screen.getByText("was 260.0%")).toBeInTheDocument();
  });

  it("converts a percent override to a fraction", async () => {
    const onOverride = vi.fn().mockResolvedValue(undefined);
    render(<DriversView drivers={drivers} payload={null} documents={{}} onOverride={onOverride} />);
    fireEvent.click(screen.getByRole("button", { name: /Capex and capitalised/ }));
    expect(screen.getByText("acquisition of Loamin Limited")).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("New value (%)"), { target: { value: "3" } });
    fireEvent.change(screen.getByLabelText("Reason"), { target: { value: "board plan" } });
    fireEvent.click(screen.getByRole("button", { name: "Override" }));
    await vi.waitFor(() =>
      expect(onOverride).toHaveBeenCalledWith("investment_to_revenue", "0.03", "board plan"),
    );
  });

  it("opens a driver's sources from its source count, with links to each document", () => {
    render(<DriversView drivers={drivers} payload={null} documents={{ d: "ar.pdf" }} />);
    const toggle = screen.getByRole("button", { name: /1 source/ });
    expect(toggle).toHaveAttribute("aria-expanded", "false");
    fireEvent.click(toggle);
    expect(toggle).toHaveAttribute("aria-expanded", "true");
    expect(
      screen.getByRole("button", { name: "View source in ar.pdf, page 4" }),
    ).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Open ar.pdf" })).toHaveAttribute(
      "href",
      "/api/backend/documents/d/file#page=4",
    );
  });
});
