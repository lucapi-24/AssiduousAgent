import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { CitationItem } from "./citation";

const citation = {
  document_id: "d1",
  page: 17,
  quote: "Net cash used in investment activities (2,582,022) (3,451)",
};

describe("CitationItem", () => {
  it("shows the cited page with the row marked and links the PDF at that page", () => {
    render(
      <ul>
        <CitationItem citation={citation} documents={{ d1: "ar.pdf" }} />
      </ul>,
    );
    expect(screen.getByRole("link", { name: "Open ar.pdf" })).toHaveAttribute(
      "href",
      "/api/backend/documents/d1/file#page=17",
    );
    fireEvent.click(screen.getByRole("button", { name: "View source in ar.pdf, page 17" }));

    const dialog = screen.getByRole("dialog", { name: "Source: ar.pdf, page 17" });
    expect(dialog).toBeInTheDocument();
    const image = screen.getByRole("img", { name: /Page 17 of ar.pdf/ });
    expect(image.getAttribute("src")).toBe(
      "/api/backend/documents/d1/pages/17/preview?quote=Net+cash+used+in+investment+activities+%282%2C582%2C022%29+%283%2C451%29",
    );
    expect(screen.getByRole("link", { name: "Open the PDF at page 17" })).toHaveAttribute(
      "href",
      "/api/backend/documents/d1/file#page=17",
    );

    fireEvent.keyDown(window, { key: "Escape" });
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });
});
