import { fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const api = vi.fn();
const postJson = vi.fn();
vi.mock("@/lib/client", () => ({
  api: (...args: unknown[]) => api(...args),
  postJson: (...args: unknown[]) => postJson(...args),
}));
vi.mock("next/navigation", () => ({
  useParams: () => ({ companyId: "c1" }),
  useRouter: () => ({ push: vi.fn() }),
}));

import { CompanyView } from "./company-view";

describe("CompanyView upload", () => {
  beforeEach(() => {
    api.mockReset();
    api.mockImplementation((path: string, init?: RequestInit) => {
      if (init?.method === "POST") return Promise.resolve({ id: "d1" });
      if (path === "/companies/c1") return Promise.resolve({ id: "c1", name: "Senus PLC" });
      return Promise.resolve([]);
    });
  });

  it("opens the file picker from the button and uploads the chosen PDFs", async () => {
    render(<CompanyView />);
    const button = await screen.findByRole("button", { name: "Upload documents" });
    const input = screen.getByLabelText<HTMLInputElement>("PDF files");
    const click = vi.spyOn(input, "click");
    fireEvent.click(button);
    expect(click).toHaveBeenCalled();

    const file = new File(["%PDF-1.7"], "ar.pdf", { type: "application/pdf" });
    fireEvent.change(input, { target: { files: [file] } });
    await vi.waitFor(() =>
      expect(api).toHaveBeenCalledWith(
        "/companies/c1/documents",
        expect.objectContaining({ method: "POST", body: expect.any(FormData) }),
      ),
    );
  });
});

describe("CompanyView plans and documents", () => {
  const run = (id: string, created_at: string, archived_at: string | null = null) => ({
    id,
    company_id: "c1",
    status: "awaiting_review",
    current_stage: "historicals",
    created_at,
    archived_at,
  });

  beforeEach(() => {
    api.mockReset();
    postJson.mockReset().mockResolvedValue({});
    api.mockImplementation((path: string) => {
      if (path === "/companies/c1") return Promise.resolve({ id: "c1", name: "Senus PLC" });
      if (path === "/companies/c1/documents")
        return Promise.resolve([
          {
            id: "d1",
            company_id: "c1",
            filename: "ar.pdf",
            size_bytes: 1,
            status: "processed",
            page_count: 31,
            document_type: "annual_report",
            error: null,
            created_at: "2026-12-10T10:00:00Z",
            processed_at: "2026-12-16T10:00:00Z",
            archived_at: null,
            extraction_version: "2",
            extraction_outdated: false,
          },
          {
            id: "d2",
            company_id: "c1",
            filename: "old.pdf",
            size_bytes: 1,
            status: "processed",
            page_count: 3,
            document_type: "agm_statement",
            error: null,
            created_at: "2026-12-10T10:00:00Z",
            processed_at: "2026-12-11T10:00:00Z",
            archived_at: null,
            extraction_version: null,
            extraction_outdated: true,
          },
          {
            id: "d3",
            company_id: "c1",
            filename: "hy.pdf",
            size_bytes: 1,
            status: "failed",
            page_count: 9,
            document_type: null,
            error: "LLMError: gemini-3.8-flash failed after 6 attempts (HTTP 429 RESOURCE_EXHAUSTED)",
            created_at: "2026-12-10T10:00:00Z",
            processed_at: null,
            archived_at: null,
            extraction_version: null,
            extraction_outdated: false,
          },
        ]);
      if (path === "/companies/c1/plan-runs")
        return Promise.resolve([
          run("p1", "2026-12-14T10:00:00Z"),
          run("p2", "2026-12-15T10:00:00Z", "2026-12-16T09:00:00Z"),
        ]);
      if (path === "/plan-runs/p1") return Promise.resolve({ ...run("p1", "2026-12-14T10:00:00Z"), stages: [] });
      return Promise.resolve([]);
    });
  });

  it("keeps a single upload button once there are documents", async () => {
    render(<CompanyView />);
    expect(await screen.findAllByRole("button", { name: /upload/i })).toHaveLength(1);
  });

  it("archives a plan, keeps archived ones behind a toggle and flags changed documents", async () => {
    render(<CompanyView />);
    expect(await screen.findByText(/documents changed after this plan started/)).toBeInTheDocument();
    // The archived plan is newer but the page shows the latest active one.
    expect(screen.getByText("shown here")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /^Restore plan/ })).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Show archived (1)" }));
    expect(screen.getByRole("button", { name: /^Restore plan/ })).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /^Archive plan/ }));
    await vi.waitFor(() =>
      expect(postJson).toHaveBeenCalledWith("/plan-runs/p1/archived", { archived: true }, "PUT"),
    );
    const aside = screen.getByRole("button", { name: "Set aside ar.pdf" });
    await vi.waitFor(() => expect(aside).toBeEnabled());
    fireEvent.click(aside);
    await vi.waitFor(() =>
      expect(postJson).toHaveBeenCalledWith("/documents/d1/archived", { archived: true }, "PUT"),
    );
  });

  it("flags documents processed with an older extraction and reprocesses any processed one", async () => {
    render(<CompanyView />);
    const reprocess = await screen.findByRole("button", { name: "Reprocess old.pdf" });
    expect(screen.getAllByText("older extraction")).toHaveLength(1);
    expect(screen.getByRole("button", { name: "Reprocess ar.pdf" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Reprocess hy.pdf" })).not.toBeInTheDocument();
    await vi.waitFor(() => expect(reprocess).toBeEnabled());
    fireEvent.click(reprocess);
    await vi.waitFor(() => expect(postJson).toHaveBeenCalledWith("/documents/d2/reprocess", {}));
  });

  it("lets a failed document be retried", async () => {
    render(<CompanyView />);
    const retry = await screen.findByRole("button", { name: "Retry hy.pdf" });
    expect(screen.queryByRole("button", { name: "Retry ar.pdf" })).not.toBeInTheDocument();
    await vi.waitFor(() => expect(retry).toBeEnabled());
    fireEvent.click(retry);
    await vi.waitFor(() => expect(postJson).toHaveBeenCalledWith("/documents/d3/reprocess", {}));
  });
});
