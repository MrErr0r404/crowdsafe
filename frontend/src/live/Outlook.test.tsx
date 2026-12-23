import { describe, expect, it } from "vitest";
import { forecast, html, run, show, text, venue, zone } from "../test/sample";
import type { Layers } from "../store";
import { MapView, OutlookList } from "./Outlook";

describe("forecast list", () => {
  it("starts with the most urgent zone and names every level in words", () => {
    const calm = forecast({ zoneId: "e", timeToRedSec: null, mainCause: null });
    const page = text(<OutlookList live={run({ forecasts: { e: calm, w: forecast() } })} venue={venue} />);
    expect(page.indexOf("West")).toBeLessThan(page.indexOf("East (Back)"));
    expect(page).toContain("High risk in about 45 s. More people enter than leave. Confidence 62%.");
    expect(page).toContain("High risk not expected within 2 min. Confidence");
    for (const level of ["Watch", "High risk", "Critical"]) expect(page).toContain(` ${level}`);
  });
  it("says unknown instead of guessing", () => {
    const page = text(<OutlookList live={run({ forecasts: { w: forecast() } }, [zone({ confidence: 0 })])} venue={venue} />);
    expect(page).toContain("Unknown. There is no recent data to forecast from.");
    expect(page).not.toContain("Confidence");
  });
});

describe("map legend", () => {
  const legend = (live = run()) => <MapView live={live} layers={{ heat: true } as Layers} positions />;
  it("shows this run's own levels", () => {
    const own = { moving: { yellow: 1.5, red: 3, critical: 4 }, standing: { yellow: 2, red: 3.5, critical: 5 } };
    const page = text(legend(run({}, undefined, { scale: own })));
    for (const x of ["under 1.5", "from 3", "from 4", "standing crowds: 2, 3.5, 5", "no data"]) expect(page).toContain(x);
    expect(text(legend())).toContain("under 2"); // a recording from before runs stored their levels
  });
  it("marks the moment shown", () => {
    show({ horizon: 60 });
    expect(html(legend())).toMatch(/aria-pressed="true">\+60 s/);
    show({ horizon: 0 });
    expect(html(legend())).toMatch(/aria-pressed="true">Now/);
  });
});
