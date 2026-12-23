import { describe, expect, it } from "vitest";
import { forecast, plan, run, text, venue, zone } from "../test/sample";
import type { Run } from "../types";
import ZonePanel from "./ZonePanel";

const panel = (live = run({ forecasts: { w: forecast() } }), id = "w") => text(<ZonePanel live={live} venue={venue} zone={id} />);
/** The value shown under a label. */
const value = (page: string, label: string) => { const l = page.split("\n"); return l[l.indexOf(label) + 1]; };

describe("zone panel", () => {
  it("shows what is measured, with units", () => {
    const page = panel();
    const seen = ["People", "Densest spot", "95% of people feel under", "Slow queue", "Walking speed", "In / out", "Density change", "High risk expected", "Data age"].map((k) => value(page, k));
    expect(seen).toEqual(["120", "3.1/m²", "2.4/m²", "7 people", "0.80 m/s", "40 / 10 per min", "+1.5/m² per min", "In 45 s", "Live"]);
  });
  it("never shows something unmeasured as a zero", () => {
    const counted = { run: { source: "manual" } as Run };
    const page = panel(run(counted, [zone({ notMeasured: ["hotspot", "speed", "flow", "queue"], avgSpeed: 0, inflowPerMin: 0, outflowPerMin: 0, queueLength: 0, dataAgeSec: 75 })]));
    for (const k of ["Densest spot", "95% of people feel under", "Slow queue", "Walking speed", "In / out"]) expect(value(page, k)).toBe("Not measured");
    expect([value(page, "People"), value(page, "Data age"), value(page, "High risk expected")]).toEqual(["120", "1.3 min", "Not known"]);
    const none = panel(run(counted, [zone({ count: 0, confidence: 0, notMeasured: ["count", "hotspot", "speed", "flow", "queue"] })]));
    expect([value(none, "People"), value(none, "Average density"), value(none, "Data age")]).toEqual(["Not counted yet", "Not measured", "No data"]);
  });
  it("gives the more cautious of the two forecasts, and 8+ at the limit", () => {
    const page = panel();
    for (const x of ["30 s\n3.5/m²", "60 s\n6.5/m²", "120 s\n8+/m²", "Confidence 62%"]) expect(page).toContain(x);
    expect(page).toContain("More people enter than leave.");
  });
  it("says when a forecast rests on the trend alone", () => {
    expect(panel(run({ forecasts: { w: forecast() } }, [zone({ notMeasured: ["flow"] })]))).toContain("Uses the recent trend only");
  });
  it("lists the exits people are guided to, for simulated runs only", () => {
    const plans = { p1: plan({ status: "active" }) };
    expect(panel(run({ plans }))).toContain("Exit 1\n70%");
    expect(panel(run())).toContain("No active guidance.");
    expect(panel(run({ plans, run: { source: "csv" } as Run }))).not.toContain("Assigned exits");
  });
  it("shows nothing for a zone that is not in the data", () => expect(panel(run({}, [zone()]), "e")).toBe(""));
});
