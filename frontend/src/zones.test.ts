import { describe, expect, it } from "vitest";
import { centre, inside, type P } from "./zones";

describe("finding places on the map", () => {
  const corner: P[] = [[0, 0], [10, 0], [10, 2], [2, 2], [2, 10], [0, 10]]; // an L shape
  it("knows which points are in a zone", () => {
    expect([[1, 1], [9, 1], [1, 9], [5, 5], [-1, 1]].map((p) => inside(p as P, corner))).toEqual([true, true, true, false, false]);
  });
  it("puts a zone's name inside the zone, whatever its shape", () => {
    expect(centre([[0, 0], [4, 0], [4, 4], [0, 4]])).toEqual([2, 2]);
    expect(inside(centre(corner), corner)).toBe(true);
  });
});
