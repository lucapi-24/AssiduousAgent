import { fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const api = vi.fn();
vi.mock("@/lib/client", () => ({ api: (...args: unknown[]) => api(...args), postJson: vi.fn() }));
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
    const button = await screen.findByRole("button", { name: "Upload PDFs" });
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
