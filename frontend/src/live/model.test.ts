import { describe, expect, it } from "vitest";
import { alertHistory, clock, countLabels, emptyLive, isCounted, outlook, parseFrame, planWith, reduce, sortedAlerts, timelineFrom, type Message } from "./model";

const msg = (type: string, payload: unknown, ms = 1000, seq = 1): Message => ({ type, seq, simTimeMs: ms, payload });
const plan = (id: string, status: string, extra = {}) => ({ id, kind: "evacuation", version: Number(id.slice(1)), status, assignments: [], activatedMs: null, ...extra });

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
  it("puts only news on the timeline", () => {
    const alert = { status: "open", count: 1, level: "red", openedMs: 5, title: "West" };
    expect(timelineFrom("alert", alert, 5)?.text).toBe("West");
    for (const old of [{ count: 2 }, { level: "yellow" }, { openedMs: 1 }, { status: "acknowledged" }]) expect(timelineFrom("alert", { ...alert, ...old }, 5)).toBeNull();
    expect(timelineFrom("incident", { type: "fire", active: false, startMs: 1, endMs: 9 }, 9)).toEqual({ ms: 9, kind: "incident", text: "Fire or smoke cleared" });
    expect(["proposed", "rejected", "expired"].map((status) => timelineFrom("plan_proposed", { id: "p1", status }, 3)?.text)).toEqual(["Plan p1 proposed", "Plan p1 rejected", undefined]);
  });
  it("keeps one history point per second and remembers the plan before the active one", () => {
    const risk = (left: number) => ({ metrics: { remaining: left }, state: { zones: [{ zoneId: "a", densityLocal: 2 }] }, risk: [] });
    let s = [msg("risk_update", risk(9), 1000), msg("risk_update", risk(8), 2000), msg("risk_update", risk(7), 2000)].reduce(reduce, emptyLive());
    expect(s.history.map((h) => [h.t, h.remaining])).toEqual([[1, 9], [2, 7]]);
    s = reduce(s, msg("plan_active", plan("p1", "completed")));
    expect(s.previousPlanId).toBe("p1");
  });
});
