import { describe, expect, it } from "vitest";
import { button, html, run, text, venue, zone } from "../test/sample";
import type { Incident, Run } from "../types";
import RunControls from "./RunControls";

const controls = (p: Parameters<typeof run>[0] = {}, operator = true, zones?: ReturnType<typeof zone>[]) => <RunControls live={run(p, zones)} venue={venue} operator={operator} control={() => {}} />;
const source = (s: string) => ({ run: { source: s } as Run });
const off = (e: ReturnType<typeof controls>, name: string) => button(e, name)!.includes("disabled");

describe("run controls", () => {
  it("pauses a running simulation and steps only a paused one", () => {
    expect([button(controls(), "Pause") !== null, off(controls(), "Step 1 s")]).toEqual([true, true]);
    const paused = controls({ status: "paused" });
    expect([button(paused, "Resume") !== null, off(paused, "Step 1 s")]).toEqual([true, false]);
    expect(button(controls({ status: "created", simTimeMs: 0 }), "Start")).not.toBeNull();
  });
  it("allows only a reset after the end, and nothing to a viewer", () => {
    const done = controls({ status: "completed" });
    expect([off(done, "Resume"), off(done, "Step 1 s"), off(done, "Reset")]).toEqual([true, true, false]);
    expect(["Pause", "Reset", "5×"].map((x) => off(controls({}, false), x))).toEqual([true, true, true]);
  });
  it("cannot pause or speed up a count made by hand", () => {
    const manual = controls(source("manual"));
    expect(["Pause", "Step 1 s", "Reset", "5×"].map((x) => button(manual, x))).toEqual([null, null, null, null]);
    expect(button(manual, "End counting")).not.toBeNull();
    expect(html(manual)).toContain("West, people");
  });
  it("asks for counts zone by zone and says how old each one is", () => {
    const page = text(controls(source("manual"), true, [zone({ dataAgeSec: 42.4 }), zone({ zoneId: "e", count: 0, notMeasured: ["count"] })]));
    expect(page).toContain("120 counted 42 s ago");
    expect(page).toContain("Not counted yet");
    expect(off(controls(source("manual")), "Save counts")).toBe(true); // nothing filled in
  });
  it("offers only the map layers a count can fill", () => {
    expect(text(controls(source("csv")))).not.toContain("Stewards");
    expect(text(controls())).toContain("Stewards");
  });
  it("names active incidents only", () => {
    const incident = (id: string, active: boolean) => ({ id, type: "exit_blocked", targetId: id, active, startMs: 5000 }) as unknown as Incident;
    const page = text(controls({ incidents: { x1: incident("x1", true), x2: incident("x2", false) } }));
    expect(page).toContain("Blocked Exit 1");
    expect(page).not.toContain("Exit 2");
    expect(text(controls())).toContain("None reported.");
  });
});
