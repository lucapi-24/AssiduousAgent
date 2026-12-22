import { fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const api = vi.fn();
vi.mock("@/lib/client", () => ({ api: (...args: unknown[]) => api(...args) }));

import { AgentActivity } from "./agent-activity";

const activity = (live: boolean) => <AgentActivity planId="p1" stage="forecast" live={live} />;
const toggle = () => screen.getByRole("button", { name: /Agent activity/ });

describe("AgentActivity", () => {
  beforeEach(() => {
    api.mockReset().mockResolvedValue([
      { id: "e1", type: "stage_started", payload: {}, created_at: "2026-12-14T10:00:00Z" },
    ]);
  });

  it("is open while the agents work and folds when they finish", async () => {
    const { rerender } = render(activity(true));
    expect(await screen.findByText("Stage started")).toBeInTheDocument();
    expect(api).toHaveBeenCalledWith("/plan-runs/p1/stages/forecast/events");
    rerender(activity(false));
    expect(toggle()).toHaveAttribute("aria-expanded", "false");
    expect(screen.queryByText("Stage started")).not.toBeInTheDocument();
  });

  it("loads nothing while folded and can be opened again", async () => {
    render(activity(false));
    expect(api).not.toHaveBeenCalled();
    fireEvent.click(toggle());
    expect(await screen.findByText("Stage started")).toBeInTheDocument();
  });

  it("keeps what the person chose when the agents finish", async () => {
    const { rerender } = render(activity(true));
    fireEvent.click(toggle());
    expect(toggle()).toHaveAttribute("aria-expanded", "false");
    fireEvent.click(toggle());
    rerender(activity(false));
    expect(await screen.findByText("Stage started")).toBeInTheDocument();
  });
});
