import { describe, expect, it } from "vitest";
import type { Venue } from "../types";
import { commit, redo, rescale, scaleFrom, snap, start, undo, type P } from "./geometry";

describe("calibration", () => {
  it("converts a known pixel distance within 1%", () => {
    // 300 px apart, drawn at 0.1 m per pixel, really 45 m
    expect(scaleFrom([0, 0], [18, 24], 0.1, 45)).toBeCloseTo(0.15, 6);
    expect(() => scaleFrom([1, 1], [1, 1], 0.1, 5)).toThrow();
    expect(() => scaleFrom([0, 0], [5, 5], 0.1, 0)).toThrow();
  });
  it("moves shapes with the blueprint", () => {
    const v = { metresPerPixel: 0.1, widthM: 100, heightM: 50, zones: [{ polygonM: [[0, 0], [10, 0], [10, 10]] }], obstacles: [], entrances: [], exits: [{ segmentM: [[0, 2], [0, 6]], widthM: 4 }] } as unknown as Venue;
    const r = rescale(v, 0.2);
    expect(r.widthM).toBe(200);
    expect(r.zones[0].polygonM[1]).toEqual([20, 0]);
    expect(r.exits[0].widthM).toBe(8);
  });
});

describe("editing", () => {
  const square: P[] = [[0, 0], [10, 0], [10, 10], [0, 10]];
  it("snaps to corners, then edges, then the grid", () => {
    expect(snap([9.8, 0.1], [square], 0.5, true)).toEqual([10, 0]);
    expect(snap([10.2, 4.9], [square], 0.5, true)).toEqual([10, 5]);
    expect(snap([20.2, 4.9], [square], 0.5, true)).toEqual([20, 5]);
    expect(snap([9.834, 0.1], [square], 0.5, false)).toEqual([9.83, 0.1]);
  });
  it("undoes and redoes", () => {
    let h = commit(commit(start(1), 2), 3);
    h = undo(h);
    expect(h.now).toBe(2);
    expect(redo(h).now).toBe(3);
    expect(redo(commit(h, 9)).now).toBe(9);
    expect(undo(start(1)).now).toBe(1);
  });
});
