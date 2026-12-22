import { act, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

const api = vi.fn();
const postJson = vi.fn();
const replace = vi.fn();
let address = "";
vi.mock("@/lib/client", () => ({
  api: (...args: unknown[]) => api(...args),
  postJson: (...args: unknown[]) => postJson(...args),
}));
vi.mock("next/navigation", () => ({
  useParams: () => ({ planId: "p1" }),
  useRouter: () => ({ replace }),
  useSearchParams: () => new URLSearchParams(address),
}));

import { PlanView } from "./plan-view";

const stage = (status: string) => ({
  id: "s1", stage: "historicals", attempt: 1, status, output: null, checks: [], error: null,
  started_at: null, finished_at: null, approved_at: null,
});
const plan = (status: string, version: number, jobs_ahead: number | null = null) => ({
  id: "p1", company_id: "c1", status, current_stage: "historicals",
  created_at: "2026-12-22T10:00:00Z", version, jobs_ahead,
});
const tick = (ms: number) => act(() => vi.advanceTimersByTimeAsync(ms));

let now = plan("pending", 1, 2);
const fullLoads = () => api.mock.calls.filter(([path]) => path === "/plan-runs/p1").length;

beforeEach(() => {
  vi.useFakeTimers();
  api.mockReset().mockImplementation(async (path: string) => {
    if (path === "/plan-runs/p1/state") return now;
    if (path === "/plan-runs/p1") return { ...now, stages: [stage(now.status)] };
    return [];
  });
  postJson.mockReset();
  replace.mockReset();
  address = "";
});
afterEach(() => vi.useRealTimers());

it("shows the place in the queue, and loads the whole plan again only when it changes", async () => {
  now = plan("pending", 1, 2);
  render(<PlanView />);
  await tick(0);
  expect(screen.getByText(/Waiting: 2 jobs ahead/)).toBeInTheDocument();
  now = plan("pending", 1, 1);
  await tick(2500);
  expect(screen.getByText(/Waiting: 1 job ahead/)).toBeInTheDocument();
  expect(fullLoads()).toBe(1);
  now = plan("running", 2);
  await tick(2500);
  expect(screen.getByText("The agents are working…")).toBeInTheDocument();
  expect(fullLoads()).toBe(2);
});

it("approves the version on screen, and shows the current plan when it had moved on", async () => {
  now = plan("awaiting_review", 3);
  render(<PlanView />);
  await tick(0);
  now = plan("awaiting_review", 4); // a colleague changes something
  postJson.mockRejectedValue(new Error("Someone else, or the agents, changed this plan"));
  fireEvent.click(screen.getByRole("button", { name: "Approve" }));
  await tick(0);
  expect(postJson).toHaveBeenCalledWith("/plan-runs/p1/approve", {
    accept_failed_checks: false,
    seen_version: 3,
  });
  expect(screen.getByText(/Someone else/)).toBeInTheDocument();
  expect(replace).not.toHaveBeenCalled();
  expect(fullLoads()).toBe(2);
});

it.each([
  ["historicals", "assumptions"],
  ["assumptions", "forecast"],
  ["forecast", "scenarios"],
  ["scenarios", "report"],
  ["report", "report"],
])("approving the %s opens the %s, even from a link to a section", async (approved, next) => {
  address = `stage=${approved}`;
  now = { ...plan("awaiting_review", 3), current_stage: approved };
  api.mockImplementation(async (path: string) =>
    path === "/plan-runs/p1"
      ? { ...now, stages: [{ ...stage("awaiting_review"), stage: approved }] }
      : [],
  );
  postJson.mockResolvedValue({ current_stage: next });
  render(<PlanView />);
  await tick(0);
  fireEvent.click(screen.getByRole("button", { name: "Approve" }));
  await tick(0);
  expect(replace).toHaveBeenLastCalledWith(`/plans/p1?stage=${next}`, { scroll: false });
});
