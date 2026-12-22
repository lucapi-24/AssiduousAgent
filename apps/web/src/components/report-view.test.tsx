import { fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import type { ReportPayload } from "@/lib/types";

import { axisTicks, ReportView } from "./report-view";

function payload(): ReportPayload {
  return {
    deck: {
      company: "Senus PLC",
      title: "Senus PLC: five-year plan and funding",
      subtitle: "Board report · 16 December 2026 · figures in EUR",
      currency: "EUR",
      prepared_on: "2026-12-16",
      slides: [
        {
          title: "Senus PLC: five-year plan and funding",
          takeaway: "The plan needs €6.40m of new funding",
          tiles: [{ label: "Revenue FY2031", value: "€2.41m", note: "19.2% a year", tone: "good" }],
          table: null,
          chart: {
            kind: "columns",
            title: "Revenue and new funding (€k)",
            categories: ["FY2026", "FY2027"],
            series: [
              { name: "Revenue", values: [998, 1190] },
              { name: "New funding in year", values: [null, -1223] },
            ],
            number_format: "#,##0",
            unit_note: "",
          },
          bullets: ["Revenue grows."],
          bullets_title: "Summary",
          footnote: "Figures are computed by code.",
          layout: "stacked",
        },
        {
          title: "Scenarios",
          takeaway: "Funding need ranges widely.",
          tiles: [],
          table: {
            columns: ["€m", "Base", "Upside", "Downside"],
            rows: [{ label: "Funding need (peak)", cells: ["6.4", "4.1", "9.0"], bold: true }],
            first_forecast_column: null,
            unit_note: "€m",
            column_weights: null,
            right_aligned: null,
          },
          chart: null,
          bullets: [],
          bullets_title: "",
          footnote: "",
          layout: "stacked",
        },
      ],
    },
    narrative: {
      headline: "The plan needs €6.40m of new funding",
      summary: ["Revenue grows."],
      funding: ["Raise it."],
      risks: ["Costs."],
      origins: { headline: "model", summary: "model", funding: "code", risks: "code" },
      edited_by: null,
    },
    checks: [{ name: "deck_under_five_slides", passed: true, difference: "0", detail: "2 slides" }],
    notes: [],
    rejected_commentary: [],
  };
}

describe("ReportView", () => {
  it("previews every slide and links to the PowerPoint", () => {
    render(<ReportView payload={payload()} downloadUrl="/api/backend/plan-runs/p/report/download" />);
    expect(screen.getByRole("link", { name: "Download PowerPoint" })).toHaveAttribute(
      "href",
      "/api/backend/plan-runs/p/report/download",
    );
    const slides = within(screen.getByRole("list", { name: "Slides" })).getAllByRole("article");
    expect(slides).toHaveLength(2);
    expect(within(slides[0]).getByText("€2.41m")).toBeInTheDocument();
    expect(within(slides[0]).getByRole("img", { name: "Revenue and new funding (€k)" })).toBeInTheDocument();
    expect(within(slides[1]).getByRole("rowheader", { name: "Funding need (peak)" })).toBeInTheDocument();
    expect(screen.getByText(/Summary points: written by the model/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Save words" })).not.toBeInTheDocument();
    // The chart has a labelled value axis.
    const chart = within(slides[0]).getByRole("img", { name: "Revenue and new funding (€k)" });
    expect(within(chart).getByText("1,000")).toBeInTheDocument();
  });

  it("picks round axis steps that include zero", () => {
    expect(axisTicks(0, 15.84)).toEqual([0, 5, 10, 15, 20]);
    expect(axisTicks(-3.76, 2.41)).toEqual([-4, -2, 0, 2, 4]);
  });

  it("sends only the sections a person changed, one point per line", async () => {
    const onEdit = vi.fn().mockResolvedValue(undefined);
    render(<ReportView payload={payload()} downloadUrl="/x" onEdit={onEdit} />);
    const save = screen.getByRole("button", { name: "Save words" });
    expect(save).toBeDisabled();
    fireEvent.change(screen.getByRole("textbox", { name: /Risk points/ }), {
      target: { value: "Hiring slips.\n\n  Churn rises. " },
    });
    fireEvent.click(save);
    expect(onEdit).toHaveBeenCalledWith({ risks: ["Hiring slips.", "Churn rises."] });
  });

  it("refuses to empty a section", () => {
    render(<ReportView payload={payload()} downloadUrl="/x" onEdit={vi.fn()} />);
    fireEvent.change(screen.getByRole("textbox", { name: /Funding points/ }), {
      target: { value: "  " },
    });
    expect(screen.getByRole("alert")).toHaveTextContent("at least one point");
    expect(screen.getByRole("button", { name: "Save words" })).toBeDisabled();
  });
});
