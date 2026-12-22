import { act, renderHook } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { usePoll } from "./use-poll";

const tick = (ms: number) => act(() => vi.advanceTimersByTimeAsync(ms));

describe("usePoll", () => {
  let hidden = false;
  beforeEach(() => {
    vi.useFakeTimers();
    hidden = false;
    vi.spyOn(document, "hidden", "get").mockImplementation(() => hidden);
  });
  afterEach(() => {
    vi.useRealTimers();
    vi.restoreAllMocks();
  });

  it("polls fast while active, slowly when idle, and gives the loader what is on screen", async () => {
    let working = true;
    const load = vi.fn(async (previous: number | null) => (previous ?? 0) + 1);
    const { result } = renderHook(() =>
      usePoll(load, { intervalMs: 100, idleMs: 1000, active: () => working }),
    );
    await tick(0);
    expect(result.current.data).toBe(1);
    await tick(100);
    expect(result.current.data).toBe(2);
    working = false;
    await tick(100);
    expect(load).toHaveBeenCalledTimes(3);
    await tick(900);
    expect(load).toHaveBeenCalledTimes(3);
    await tick(100);
    expect(load).toHaveBeenCalledTimes(4);
  });

  it("asks for nothing while the tab is hidden and catches up when it is shown", async () => {
    const load = vi.fn(async () => 1);
    renderHook(() => usePoll(load, { intervalMs: 100, active: () => true }));
    await tick(0);
    hidden = true;
    await tick(5000);
    expect(load).toHaveBeenCalledTimes(1);
    hidden = false;
    document.dispatchEvent(new Event("visibilitychange"));
    await tick(0);
    expect(load).toHaveBeenCalledTimes(2);
  });

  it("keeps what is on screen when a reload fails, and retries more slowly", async () => {
    const load = vi.fn<() => Promise<string>>().mockResolvedValueOnce("plan");
    load.mockRejectedValue(new Error("The server is busy"));
    const { result } = renderHook(() => usePoll(load, { intervalMs: 100, active: () => true }));
    await tick(100);
    expect(load).toHaveBeenCalledTimes(2);
    expect(result.current).toMatchObject({ data: "plan", error: null });
    await tick(199);
    expect(load).toHaveBeenCalledTimes(2);
    await tick(1);
    expect(load).toHaveBeenCalledTimes(3);
    await tick(399);
    expect(load).toHaveBeenCalledTimes(3);
  });
});
