import { describe, expect, it } from "vitest";

import { isSafePath, isSameOrigin, needsOriginCheck } from "./same-origin";

describe("same-origin guard", () => {
  it("accepts only the app's own origin", () => {
    expect(isSameOrigin("http://localhost:3000", "localhost:3000")).toBe(true);
    expect(isSameOrigin("https://evil.example", "localhost:3000")).toBe(false);
    expect(isSameOrigin(null, "localhost:3000")).toBe(false);
    expect(isSameOrigin("not a url", "localhost:3000")).toBe(false);
  });

  it("checks only unsafe methods", () => {
    expect(needsOriginCheck("GET")).toBe(false);
    expect(needsOriginCheck("post")).toBe(true);
  });

  it("forwards plain path segments only", () => {
    expect(isSafePath(["plan-runs", "123e4567", "drivers"])).toBe(true);
    expect(isSafePath([".."])).toBe(false);
    expect(isSafePath(["a%2Fb"])).toBe(false);
    expect(isSafePath([])).toBe(false);
  });
});
