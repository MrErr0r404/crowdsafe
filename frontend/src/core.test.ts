import { describe, expect, it } from "vitest";
import { commit, redo, rescale, scaleFrom, snap, start, undo, type P } from "./editor/geometry";
import { clockAfter, minutesBetween, percents, shares } from "./entry/model";
import { alertHistory, clock, countLabels, emptyLive, isCounted, outlook, parseFrame, planWith, reduce, sortedAlerts, type Message } from "./live/model";
import type { Venue } from "./types";
import { changes, sampleAt, type Sample } from "./video/model";

const msg = (type: string, payload: unknown, ms = 1000, seq = 1): Message => ({ type, seq, simTimeMs: ms, payload });
const plan = (id: string, status: string, extra = {}) => ({ id, kind: "evacuation", version: Number(id.slice(1)), status, assignments: [], activatedMs: null, ...extra });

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

describe("live state", () => {
  it("parses a binary frame", () => {
    const b = new ArrayBuffer(16 + 10), v = new DataView(b);
    v.setUint32(0, 0x43534631);
    v.setUint32(4, 7, true);
    v.setUint32(8, 1500, true);
    v.setUint32(12, 2, true);
    [100, 200, 300, 400].forEach((x, i) => v.setUint16(16 + i * 2, x, true));
    v.setUint8(24, 35);
    v.setUint8(25, 51);
    const f = parseFrame(b)!;
    expect([f.simTimeMs, f.n, ...f.xy, ...f.rho]).toEqual([1500, 2, 100, 200, 300, 400, 35, 51]);
    expect(parseFrame(new ArrayBuffer(4))).toBeNull();
  });
  it("a newer proposal replaces an older one but never the active plan", () => {
    let s = reduce(emptyLive(), msg("plan_active", plan("p1", "active")));
    s = reduce(s, msg("plan_proposed", plan("p2", "proposed")));
    s = reduce(s, msg("plan_proposed", plan("p3", "proposed")));
    expect(planWith(s, "active")?.id).toBe("p1");
    expect(planWith(s, "proposed")?.id).toBe("p3");
    expect(s.plans.p2.status).toBe("expired");
  });
  it("sorts escalated and open alerts first and hides resolved ones", () => {
    const a = (id: string, x = {}) => ({ id, level: "red", status: "open", openedMs: 0, escalated: false, ...x });
    let s = emptyLive();
    for (const x of [a("1", { status: "acknowledged", level: "critical" }), a("2"), a("3", { level: "critical", escalated: true }), a("4", { status: "resolved" })]) s = reduce(s, msg("alert", x));
    expect(sortedAlerts(s).map((x) => x.id)).toEqual(["3", "2", "1"]);
    expect(alertHistory(s).map((x) => x.id)).toEqual(["4"]);
  });
  it("a snapshot replaces everything, and a reset clears the old run", () => {
    const snap = { run: { id: "r" }, status: "running", speed: 2, analytics: { metrics: {} }, forecasts: [], alerts: [], incidents: [], plans: [plan("p1", "active", { activatedMs: 500 })], announcements: [], staff: [], corridorM: [], obstacles: [] };
    let s = reduce(reduce(emptyLive(), msg("alert", { id: "old", status: "open" })), msg("snapshot", snap, 2000, 50));
    expect(Object.keys(s.alerts)).toEqual([]);
    expect([s.seq, s.speed, s.timeline.length]).toEqual([50, 2, 1]);
    s = reduce(s, msg("run_status", { status: "created", speed: 1 }, 0, 51));
    expect([s.run?.id, Object.keys(s.plans).length, s.timeline.length]).toEqual(["r", 0, 0]);
  });
  it("lists the most urgent zone first and never forecasts from missing data", () => {
    const h = (horizonSec: number, trend: number, flowBalance: number) => ({ horizonSec, trend, flowBalance, low: 0, high: 9, level: "yellow" });
    const bands = { yellow: 2, red: 4, critical: 5 };
    const s = { ...emptyLive(), analytics: { bands: { a: bands, b: bands, c: bands }, risk: [{ zoneId: "a", level: "green" }, { zoneId: "b", level: "red" }, { zoneId: "c", level: "unknown" }],
      state: { zones: [{ zoneId: "a", densityLocal: 3 }, { zoneId: "b", densityLocal: 1 }, { zoneId: "c", densityLocal: 5 }] } },
      forecasts: { a: { timeToRedSec: null, horizons: [h(30, 3, 3)] }, b: { timeToRedSec: 40, horizons: [h(30, 2.5, 3.5)] }, c: { timeToRedSec: 0, horizons: [] } } } as any;
    const o = outlook(s);
    expect(o.map((x) => x.zoneId)).toEqual(["b", "a", "c"]);
    expect(o[0].steps.map((x) => [x.sec, x.density, x.level])).toEqual([[0, 1, "green"], [30, 3.5, "yellow"]]);
    expect(o[2].steps).toEqual([]);
  });
  it("never shows an uncounted zone as empty", () => {
    const z = (zoneId: string, notMeasured: string[]) => ({ zoneId, count: 0, densityLocal: 0, notMeasured });
    expect(countLabels({ state: { zones: [z("a", ["count"]), z("b", [])] } } as any)).toEqual({ a: "not counted yet", b: "0 people, 0.0/m²" });
  });
  it("treats runs saved before sources existed as simulated", () => {
    expect([isCounted({} as any), isCounted({ source: "manual" } as any), isCounted(null)]).toEqual([false, true, false]);
  });
  it("formats run time", () => expect(clock(65_000)).toBe("1:05"));
});

describe("video count", () => {
  const sample = (t: number, level: string) => ({ t, people: [], zones: [{ zoneId: "w", level }] }) as unknown as Sample;
  const s = [sample(0, "green"), sample(1, "yellow"), sample(2, "yellow"), sample(3, "green")];
  it("finds the counts that belong to a moment", () => {
    expect([0, 1.9, 2, 99].map((t) => sampleAt(s, t)!.t)).toEqual([0, 1, 2, 3]);
    expect(sampleAt([], 1)).toBeUndefined();
  });
  it("lists level changes only", () => expect(changes(s).map((c) => [c.t, c.zone.level, c.worse])).toEqual([[1, "yellow", true], [3, "green", false]]));
});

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
});
