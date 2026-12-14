import { describe, expect, it } from "vitest";

import { formatAmount, formatDriverValue, formatKpi, humanise, parseDriverInput } from "./format";

describe("format", () => {
  it("shows negatives in brackets like the statements", () => {
    expect(formatAmount("-178355.000000")).toBe("(178,355)");
    expect(formatAmount("998002")).toBe("998,002");
  });

  it("shows ratio drivers as percent and parses percent input back to a fraction", () => {
    expect(formatDriverValue("ratio", "0.1924")).toBe("19.2%");
    expect(formatDriverValue("days", "171.68")).toBe("172 days");
    expect(parseDriverInput("ratio", "25%")).toBe("0.25");
    expect(parseDriverInput("amount", "49,104")).toBe("49104");
    expect(parseDriverInput("ratio", "abc")).toBeNull();
  });

  it("formats KPIs by kind and humanises keys", () => {
    expect(formatKpi("gross_margin", "0.8213")).toBe("82.1%");
    expect(formatKpi("runway_months", "1.418")).toBe("1.4 months");
    expect(humanise("cash_from_operations")).toBe("Cash from operations");
  });
});
