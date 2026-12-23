import { beforeEach, describe, expect, it } from "vitest";
import { button, signInAs, text } from "../test/sample";
import type { EntryPlan } from "../types";
import PlanResult, { type Result } from "./PlanResult";

const result = (p: Partial<Result> = {}): Result => ({
  result: "fail", slowAtMin: 40, pauseAtMin: 47.4, lastInMin: 75, outsideAtStart: 450,
  gates: [{ entranceId: "g", name: "Gate North", lanes: 3, lanesNeeded: 5, people: 1500, maxWaitMin: 0.4, maxQueue: 1350, peakAtMin: 60, queueHolds: null }],
  zones: [{ zoneId: "w", name: "West", people: 1200, capacity: 600, slowAtMin: null, pauseAtMin: 47.4 }],
  findings: [], cases: [{ label: "Your plan", maxWaitMin: 45, maxQueue: 1350, lanes: 3, lanesNeeded: 5, ok: false }], series: [], ...p,
});
const page = (r = result(), busy = false) => <PlanResult venueId="room" plan={{ durationMin: 60 } as EntryPlan} opens="23:30" res={r} busy={busy} setBusy={() => {}} />;

beforeEach(() => signInAs("operator"));

describe("entry plan result", () => {
  it("turns minutes into clock times, past midnight too", () => {
    const seen = text(page());
    expect(seen).toContain("Pause entry\n00:17");
    expect(seen).toContain("Not needed\n00:17"); // the zone: no slowing, but a pause
    expect(seen).toContain("1,350\n00:30"); // the gate's longest queue
  });
  it("shows the last arrival when entry never has to pause", () => {
    const seen = text(page(result({ pauseAtMin: null })));
    expect(seen).toContain("Last person in\n00:45");
    expect(seen).not.toContain("still have to pause");
  });
  it("compares lanes needed with lanes open and marks what fails", () => {
    const seen = text(page());
    expect(seen).toContain("5\n you have 3");
    expect(seen).toContain("Under 1 min");
    expect(seen).toContain("Not known"); // no queuing space was given
    expect(seen).toContain("◆ Fail");
    expect(seen).toContain("These are estimates.");
  });
  it("lets only an operator use the simulator, one at a time", () => {
    const name = "Check crowding in the simulator";
    expect(button(page(), name)).not.toContain("disabled");
    expect(button(page(result(), true), name)).toContain("disabled");
    signInAs("viewer");
    expect(button(page(), name)).toContain("disabled");
  });
});
