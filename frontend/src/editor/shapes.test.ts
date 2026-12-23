import { describe, expect, it } from "vitest";
import type { Venue } from "../types";
import type { P } from "./geometry";
import { draw, duplicate, edit, find, pointsOf, remove, reshape } from "./shapes";

const empty = { id: "v", zones: [], exits: [], entrances: [], obstacles: [] } as unknown as Venue;
const square: P[] = [[0, 0], [10, 0], [10, 10], [0, 10]];

describe("drawing shapes", () => {
  it("gives a new zone its area, capacity and the next letter", () => {
    const [one] = draw(empty, "walkable", square), [two, sel] = draw(one, "walkable", square);
    expect(two.zones.map((z) => z.name)).toEqual(["Zone A", "Zone B"]);
    expect([two.zones[1].areaM2, two.zones[1].capacity, two.zones[1].stepFree]).toEqual([100, 200, true]);
    expect(find(two, sel)?.name).toBe("Zone B");
    expect(new Set(two.zones.map((z) => z.id)).size).toBe(2);
  });
  it("lets nobody stand on a stage and marks stairs as not step-free", () => {
    expect(draw(empty, "stage", square)[0].zones[0].capacity).toBe(0);
    expect(draw(empty, "stairs", square)[0].zones[0].stepFree).toBe(false);
  });
  it("makes doors and walls from their two ends", () => {
    const [v] = draw(draw(draw(empty, "exit", [[0, 0], [3, 4]])[0], "entrance", [[1, 0], [2, 0]])[0], "barrier", [[5, 5], [9, 5]]);
    expect([v.exits[0].name, v.exits[0].widthM, v.entrances[0].name, v.obstacles[0].name, v.obstacles[0].kind]).toEqual(["Exit 1", 5, "Gate 1", "Barrier 1", "barrier"]);
  });
});

describe("changing shapes", () => {
  const [v, sel] = draw(draw(empty, "exit", [[0, 0], [3, 4]])[0], "walkable", square);
  it("copies a shape 2 m away under a new id", () => {
    const [next, copy] = duplicate(v, sel);
    expect(pointsOf(find(next, copy)!)[0]).toEqual([2, 2]);
    expect([copy.id === sel.id, find(next, copy)!.name]).toEqual([false, "Zone A copy"]);
  });
  it("changes only the chosen shape and never the venue it was given", () => {
    const before = JSON.stringify(v), next = edit(reshape(v, sel, (p) => p.slice(0, 3)), sel, { name: "Pit" });
    expect([find(next, sel)!.name, pointsOf(find(next, sel)!).length]).toEqual(["Pit", 3]);
    expect(next.exits).toEqual(v.exits);
    expect(JSON.stringify(v)).toBe(before);
    expect(remove(v, sel).zones).toEqual([]);
    expect(find(v, null)).toBeNull();
  });
});
