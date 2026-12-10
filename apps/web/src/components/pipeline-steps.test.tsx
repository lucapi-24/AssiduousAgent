import { render, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { PipelineSteps } from "./pipeline-steps";

describe("PipelineSteps", () => {
  it("renders the six stages in order", () => {
    render(<PipelineSteps />);
    const items = within(screen.getByRole("list", { name: "Plan stages" })).getAllByRole(
      "listitem",
    );
    expect(items).toHaveLength(6);
    expect(items[0]).toHaveTextContent("Document ingestion");
    expect(items[5]).toHaveTextContent("Board report");
  });
});
