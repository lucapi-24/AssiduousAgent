import { describe, expect, it } from "vitest";

import { safeNext } from "./login-form";

describe("safeNext", () => {
  it("follows only relative paths on this site", () => {
    expect(safeNext("/plans/1")).toBe("/plans/1");
    expect(safeNext("//evil.example")).toBe("/");
    expect(safeNext("https://evil.example")).toBe("/");
    expect(safeNext(null)).toBe("/");
  });
});
