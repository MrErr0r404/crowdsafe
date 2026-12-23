import { describe, expect, it } from "vitest";
import { changes, sampleAt, type Sample } from "./model";

describe("video count", () => {
  const sample = (t: number, level: string) => ({ t, people: [], zones: [{ zoneId: "w", level }] }) as unknown as Sample;
  const s = [sample(0, "green"), sample(1, "yellow"), sample(2, "yellow"), sample(3, "green")];
  it("finds the counts that belong to a moment", () => {
    expect([0, 1.9, 2, 99].map((t) => sampleAt(s, t)!.t)).toEqual([0, 1, 2, 3]);
    expect(sampleAt([], 1)).toBeUndefined();
  });
  it("lists level changes only", () => expect(changes(s).map((c) => [c.t, c.zone.level, c.worse])).toEqual([[1, "yellow", true], [3, "green", false]]));
});
