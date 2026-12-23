import { beforeEach, describe, expect, it } from "vitest";
import { button, plan, run, signInAs, text, venue } from "../test/sample";
import type { Run } from "../types";
import Decision from "./Decision";

beforeEach(() => signInAs("operator"));
const decision = (p: Parameters<typeof run>[0] = {}) => <Decision live={run(p)} venue={venue} />;
const proposed = (p = {}) => decision({ plans: { p1: plan(p) } });
const off = (e: ReturnType<typeof decision>, name: string) => button(e, name)!.includes("disabled");

describe("a proposed plan", () => {
  it("shows the gain, the changes and the time left", () => {
    const page = text(proposed());
    for (const x of ["high urgency, expires in 30 s", "4.0 min", "instead of 8.0 min", "West to Exit 2", "50% → 30%", "84 people"]) expect(page).toContain(x);
  });
  it("lets an operator decide a routine plan and a viewer nothing", () => {
    expect(["Approve", "Modify", "Reject", "Test first"].map((x) => off(proposed(), x))).toEqual([false, false, false, false]);
    signInAs("viewer");
    expect(["Approve", "Modify", "Reject", "Test first"].map((x) => off(proposed(), x))).toEqual([true, true, true, true]);
  });
  it("leaves a full evacuation to a supervisor, but anyone in charge may reject it", () => {
    const full = proposed({ scope: "full" });
    expect([off(full, "Approve"), off(full, "Modify"), off(full, "Reject")]).toEqual([true, true, false]);
    expect(text(full)).toContain("A supervisor has to approve");
    signInAs("supervisor");
    expect(off(full, "Approve")).toBe(false);
  });
  it("warns loudly when no safe plan exists", () => {
    const page = text(proposed({ valid: false, violations: ["East becomes critical."] }));
    expect(page).toContain("not a safe plan");
    expect(page).toContain("East becomes critical.");
  });
  it("offers no route changes for entry control", () => {
    const inflow = proposed({ kind: "inflow", action: "Hold entry." });
    expect(text(inflow)).toContain("Entry control");
    expect([button(inflow, "Modify"), button(inflow, "Test first")]).toEqual([null, null]);
  });
});

describe("without a proposed plan", () => {
  it("shows the active plan, who approved it and what is still held", () => {
    const page = text(<Decision venue={venue} live={run({ plans: { p1: plan({ status: "active", decidedBy: "ravi" }) } }, undefined, { release: { w: 0, e: 40 } })} />);
    expect(page).toContain("Approved by ravi");
    expect(page).toContain("released");
    expect(page).toContain("release in 40 s");
  });
  it("explains a baseline run and offers no plans in it", () => {
    const baseline = decision({ run: { strategy: "baseline" } as Run });
    expect(text(baseline)).toContain("without guidance");
    expect(button(baseline, "Ask for a plan")).toBeNull();
    expect(button(decision(), "Ask for a plan")).not.toBeNull();
    expect(button(decision({ status: "completed" }), "Ask for a plan")).toBeNull();
  });
});
