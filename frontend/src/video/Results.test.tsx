import { describe, expect, it } from "vitest";
import { text } from "../test/sample";
import type { Doc, Sample } from "./model";
import Results from "./Results";

const sample = (t: number, p: object): Sample => ({ t, people: [], zones: [{ zoneId: "w", count: 4, density: 1.26, level: "green", reasons: [], timeToRedSec: null, ...p }] });
const page = (samples: Sample[], now = samples[0], watching = false) => text(<Results now={now} seek={() => {}} watching={watching}
  doc={{ samples, zoneNames: { w: "West door" }, areas: [{ zoneId: "w" }] } as unknown as Doc} />);

describe("video count results", () => {
  it("shows the count, the density and the highest count", () => {
    expect(page([sample(0, {}), sample(1, { count: 9 })])).toContain("West door\n4\n1.3/m²\n Normal\nNo warning\n9");
  });
  it("says a covered lens is unknown, not empty", () => {
    const seen = page([sample(0, { count: null, density: null, level: "unknown" })]);
    expect(seen).toContain("Not known\nNot known\n Unknown\nThe picture is blank or covered");
  });
  it("lists when a level changed and why", () => {
    const seen = page([sample(0, {}), sample(65, { level: "red", reasons: ["Local density is 4.4."], timeToRedSec: 0 }), sample(90, {})]);
    expect(seen).toContain("1:05\nWest door: High risk\n Local density is 4.4.");
    expect(seen).toContain("West door: back to Normal");
    expect(page([sample(0, {})])).toContain("Every zone stayed normal.");
  });
  it("always warns that dense crowds are undercounted", () => expect(page([sample(0, {})])).toContain("usually higher than the count"));
  it("offers a check by hand only while the video is open", () => {
    expect(page([sample(0, {})], undefined, true)).toContain("Check it by hand");
    expect(page([sample(0, {})])).not.toContain("Check it by hand");
  });
});
