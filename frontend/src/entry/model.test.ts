import { describe, expect, it } from "vitest";
import { clockAfter, minutesBetween, percents, problemWith, shares } from "./model";

describe("entry planner", () => {
  it("counts minutes past midnight", () => {
    expect(minutesBetween("23:30", "00:15")).toBe(45);
    expect(clockAfter("23:30", 44.6)).toBe("00:15");
  });
  it("only accepts percentages that total 100", () => {
    expect(shares([25, 75])).toEqual([0.25, 0.75]);
    expect(shares([50, 40])).toBeNull();
    expect(shares([120, -20])).toBeNull();
    expect(percents([1, 1, 1]).reduce((a, b) => a + b)).toBe(100);
    expect(percents([1, 0, 0])).toEqual([100, 0, 0]);
  });
  it("names the first thing that stops a plan", () => {
    const gate = [{ lanes: 2, share: 100 }];
    expect(problemWith(60, [1], [1], gate, [1])).toBe("");
    expect(problemWith(4, null, null, [], null)).toContain("between 5 minutes and 12 hours");
    expect(problemWith(60, null, [1], gate, [1])).toContain("four arrival parts");
    expect(problemWith(60, [1], null, gate, [1])).toContain("each gate");
    expect(problemWith(60, [1], [1], [{ lanes: 0, share: 100 }, { lanes: 3, share: 0 }], [1])).toContain("at least one lane");
    expect(problemWith(60, [1], [1], gate, null)).toContain("each zone");
  });
});
