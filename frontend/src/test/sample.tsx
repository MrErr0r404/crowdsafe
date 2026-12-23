// A small run to show on screen in tests: a west and an east zone, two exits.
import type { ReactElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { emptyLive, type Analytics, type LiveState } from "../live/model";
import { useStore, type Role } from "../store";
import type { Alert, EvacuationPlan, Run, Venue, ZoneForecast, ZoneState } from "../types";

/** The visible text, one piece per element. */
export const text = (e: ReactElement) => html(e).replace(/<[^>]+>/g, "\n").replace(/\n+/g, "\n").replace(/&#x27;/g, "'").replace(/&amp;/g, "&").trim();
export const html = (e: ReactElement) => renderToStaticMarkup(e);
/** The opening tag of each button, to see which ones are switched off. */
export const button = (e: ReactElement, name: string) => html(e).match(new RegExp(`<button[^>]*>${name}</button>`))?.[0] ?? null;
/** Rendering to text reads the store's first state, so that is what has to change. */
export const show = (p: object) => Object.assign(useStore.getInitialState(), p);
export const signInAs = (role: Role | null) => show({ user: role && { name: "asha", role } });

const box = (x: number) => [[x, 0], [x + 10, 0], [x + 10, 10], [x, 10]] as [number, number][];
export const venue = {
  id: "room", name: "Room", widthM: 20, heightM: 10, metresPerPixel: 0.1, entrances: [], obstacles: [], fallbackPlan: null,
  zones: [{ id: "w", name: "West", type: "walkable", polygonM: box(0) }, { id: "e", name: "East (Back)", type: "walkable", polygonM: box(10) }],
  exits: [{ id: "x1", name: "Exit 1", segmentM: [[0, 4], [0, 6]] }, { id: "x2", name: "Exit 2 (Far)", segmentM: [[20, 4], [20, 6]] }],
} as unknown as Venue;

export const zone = (p: Partial<ZoneState> = {}): ZoneState => ({
  zoneId: "w", count: 120, densityAvg: 1.2, densityP95: 2.4, densityLocal: 3.1, avgSpeed: 0.8, slowdown: 0, movingShare: 1, counterflowShare: 0, hotspotM: null,
  inflowPerMin: 40, outflowPerMin: 10, queueLength: 7, confidence: 1, dataAgeSec: 0, notMeasured: [], ...p,
});
export const forecast = (p: Partial<ZoneForecast> = {}): ZoneForecast => ({
  zoneId: "w", simTimeMs: 60_000, timeToRedSec: 45, changePerMin: 1.5, confidence: 0.62, mainCause: "INFLOW_EXCEEDS_OUTFLOW",
  horizons: [30, 60, 120].map((horizonSec, i) => ({ horizonSec, trend: 3 + i, flowBalance: [3.5, 6.5, 8][i], low: 3, high: 9, level: (["yellow", "red", "critical"] as const)[i] })), ...p,
});
export const alert = (p: Partial<Alert> = {}): Alert => ({
  id: "a1", runId: "r", zoneId: "w", zoneName: "West", level: "red", cause: "DENSITY_HIGH", title: "West: High risk (4.2/m²)", predicted: false, timeToRedSec: null, confidence: 1,
  reasons: [{ code: "DENSITY_RISING", text: "Density may rise.", value: 1, threshold: null }, { code: "DENSITY_HIGH", text: "Local density is 4.2.", value: 4.2, threshold: 4 }],
  openedMs: 45_000, lastMs: 60_000, count: 1, status: "open", escalated: false, acknowledgedBy: "", resolvedMs: null, ...p,
});
export const plan = (p: Partial<EvacuationPlan> = {}): EvacuationPlan => ({
  id: "p1", runId: "r", kind: "evacuation", scope: "routine", version: 1, status: "proposed", createdMs: 0, expiresMs: 90_000, activatedMs: null, inflow: [], etaSec: 240, etaRangeSec: [200, 300],
  assignments: [{ zoneId: "w", exitId: "x1", share: 0.7, pathM: [], releaseAtSec: 0 }, { zoneId: "w", exitId: "x2", share: 0.3, pathM: [], releaseAtSec: 0 }],
  noActionEtaSec: 480, exitLoads: [{ exitId: "x1", people: 84, finishSec: 90, capacityPerMin: 180 }], releaseOrder: [], action: "Send 70% of West to Exit 1.", urgency: "high", rationale: "Exit 2 is slow.",
  expectedEffect: "It clears sooner.", riskOfInaction: "", limitations: ["An estimate."], confidence: 0.8, confidenceLabel: "high", valid: true, violations: [], diffFrom: "", trigger: "",
  diff: [{ zoneId: "w", exitId: "x2", fromShare: 0.5, toShare: 0.3, why: "shortens the queue" }], decidedBy: "", decisionReason: "", ...p,
});

/** One minute into a run. Pass zones to change what is known about them. */
export function run(p: Partial<LiveState> = {}, zones = [zone(), zone({ zoneId: "e", count: 0, densityLocal: 0.5 })], more: Partial<Analytics> = {}): LiveState {
  const bands = { yellow: 2, red: 4, critical: 5 };
  return {
    ...emptyLive(), run: { id: "r", strategy: "optimized", source: "simulation" } as Run, status: "running", simTimeMs: 60_000,
    analytics: {
      phase: "egress", release: {}, bands: Object.fromEntries(zones.map((z) => [z.zoneId, bands])),
      state: { runId: "r", simTimeMs: 60_000, source: "simulation", zones, exits: [], remaining: 120, exited: 0 },
      risk: zones.map((z) => ({ zoneId: z.zoneId, level: z.confidence ? "yellow" : "unknown", score: 41, profile: "moving", confidence: z.confidence, reasons: [], timeToRedSec: 45 })),
      metrics: { remaining: 120, exited: 0, total: 200, outsideQueue: 0, peakDensity: 3.1, personSecRed: 0, reducedMobilityRemaining: 0, clearanceSec: null, egressStartSec: 0, redZones: 0 }, ...more,
    } as unknown as Analytics, ...p,
  };
}
