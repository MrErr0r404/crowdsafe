import { useMemo } from "react";
import MapCanvas from "../components/MapCanvas";
import { frames, useStore } from "../store";
import type { Venue } from "../types";
import type { P } from "../zones";
import type { Placing } from "./IncidentMenu";
import { clock, countLabels, densityLevels, isCounted, outlook, perM2, planWith, type Analytics, type LiveState } from "./model";

const subscribe = (cb: () => void) => { frames.listeners.add(cb); return () => { frames.listeners.delete(cb); }; };
const frame = () => frames.current;
const byZone = <T, V>(rows: T[], key: (x: T) => string, value: (x: T) => V) => Object.fromEntries(rows.map((x) => [key(x), value(x)]));

/** What the map shows for now: people, levels, head counts and hotspots. */
function present(a: Analytics, counted: boolean) {
  return {
    frame, levels: byZone(a.risk, (r) => r.zoneId, (r) => r.level), hotspots: byZone(a.state.zones, (z) => z.zoneId, (z) => z.hotspotM as P | null),
    // Counts have no positions, so whole zones are coloured instead of drawing detail nobody knows.
    shade: counted ? densityLevels(a) : undefined, details: counted ? countLabels(a) : undefined,
  };
}

/** What it shows for a moment ahead. A forecast is per zone, so there are no people or hotspots in it. */
function future(live: LiveState, horizon: number) {
  const ahead = outlook(live).map((o) => ({ zone: o.zoneId, step: o.steps.find((s) => s.sec === horizon) }));
  const levels = byZone(ahead, (x) => x.zone, (x) => x.step?.level ?? "unknown" as const);
  return { levels, shade: levels, details: byZone(ahead, (x) => x.zone, (x) => (x.step ? `${perM2(x.step.density)}/m² predicted` : "no forecast")) };
}

/** The proposed plan with the active one behind it, or the active plan with the one before it. */
function routes(live: LiveState) {
  const active = planWith(live, "active"), proposed = planWith(live, "proposed");
  const before = proposed ? active : live.previousPlanId ? live.plans[live.previousPlanId] : null;
  return { routes: (proposed ?? active)?.assignments, oldRoutes: before?.assignments };
}

/** staleSec: seconds since the last update, when that is too long. */
export default function LiveMap({ live, venue, placing, cancel, staleSec }: { live: LiveState; venue: Venue; placing: Placing | null; cancel: () => void; staleSec: number | null }) {
  const { layers, zone, horizon, set } = useStore();
  const a = live.analytics!, counted = isCounted(live.run);
  const view = useMemo(() => (horizon ? future(live, horizon) : present(a, counted)), [a, live.forecasts, horizon, counted]);
  return (
    <div className={staleSec === null ? "mapwrap" : "mapwrap stale"}>
      <MapCanvas venue={venue} layers={layers} subscribe={subscribe} {...view} {...routes(live)} counts={byZone(a.state.zones, (z) => z.zoneId, (z) => z.count)} scale={a.scale?.moving}
        exits={a.state.exits} incidents={Object.values(live.incidents)} obstacles={live.obstacles}
        staff={live.staff} corridor={live.corridorM} selected={zone} onZone={(z) => set({ zone: z })} onPoint={placing?.place}
        label={`Map of ${venue.name}. ${a.metrics.remaining} people inside. ${a.metrics.redZones} zones need action.`} />
      {horizon > 0 && !placing && <div className="forecasttag" role="status"><strong>FORECAST</strong> {horizon} s ahead of {clock(live.simTimeMs)}. An estimate for whole zones, not for exact spots.</div>}
      {placing && <div className="hint" role="status">{placing.hint} <button onClick={cancel}>Cancel</button></div>}
      {staleSec !== null && <div className="staletag" role="alert"><strong>Data stale</strong> Last update {Math.round(staleSec)} s ago. Do not rely on this view.</div>}
      {!counted && live.run?.strategy === "baseline" && <div className="corner">Baseline run: no guidance is offered.</div>}
    </div>
  );
}
