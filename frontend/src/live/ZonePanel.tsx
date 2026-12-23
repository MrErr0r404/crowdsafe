import { CartesianGrid, Line, LineChart, ReferenceLine, ResponsiveContainer, XAxis, YAxis } from "recharts";
import { COLORS, LevelTag } from "../components/ui";
import { useStore } from "../store";
import type { RiskEvent, Venue, ZoneForecast, ZoneState } from "../types";
import { causeText, clock, duration, perM2, planWith, predicted, type LiveState } from "./model";

/** Everything known about one zone: numbers, forecast, reasons and guidance. */
export default function ZonePanel({ live, venue, zone }: { live: LiveState; venue: Venue; zone: string }) {
  const set = useStore((s) => s.set);
  const a = live.analytics!, z = a.state.zones.find((x) => x.zoneId === zone), r = a.risk.find((x) => x.zoneId === zone), f = live.forecasts[zone];
  const name = venue.zones.find((x) => x.id === zone)!.name;
  if (!z || !r) return null;
  const simulated = live.run?.source === "simulation";
  return (
    <section className="grow" aria-label={name}>
      <div className="head"><h2>{name}</h2><button className="small" onClick={() => set({ zone: null })}>Back to alerts</button></div>
      <p><LevelTag level={r.level} /> <span className="dim">score {Math.round(r.score)}, {r.profile} thresholds, {Math.round(r.confidence * 100)}% data confidence</span></p>
      <Numbers z={z} r={r} f={f} simulated={simulated} />
      <h3>Local density: last 2 minutes and forecast range</h3>
      <DensityChart live={live} z={z} f={f} />
      {f && <ForecastTable f={f} trendOnly={z.notMeasured.includes("flow")} />}
      <h3>Why</h3>
      {r.reasons.length ? <ul className="plain">{r.reasons.map((x) => <li key={x.code + x.text}><span>{x.text}</span><code>{x.code}</code></li>)}</ul> : <p className="dim">Nothing unusual.</p>}
      {simulated && <AssignedExits live={live} venue={venue} zone={zone} />}
    </section>
  );
}

const highRisk = (sec: number | null) => (sec === null ? "Not within 2 min" : sec === 0 ? "Now" : `In ${duration(sec)}`);
const age = (sec: number) => (sec < 1 ? "Live" : duration(sec));
const walking = (z: ZoneState) => (z.movingShare > 0.05 ? `${z.avgSpeed.toFixed(2)} m/s` : "Standing");

function Numbers({ z, r, f, simulated }: { z: ZoneState; r: RiskEvent; f?: ZoneForecast; simulated: boolean }) {
  // A number the source cannot give must never look like a real zero.
  const known = (k: ZoneState["notMeasured"][number], v: string, none = "Not measured") => (z.notMeasured.includes(k) ? none : v);
  const rows: [string, string][] = [
    ["People", known("count", String(z.count), "Not counted yet")],
    ["Densest spot", known("hotspot", `${z.densityLocal.toFixed(1)}/m²`)],
    ["Average density", known("count", `${z.densityAvg.toFixed(1)}/m²`)],
    ["95% of people feel under", simulated ? `${z.densityP95.toFixed(1)}/m²` : "Not measured"],
    ["Density change", f ? `${f.changePerMin > 0 ? "+" : ""}${f.changePerMin.toFixed(1)}/m² per min` : "Not known"],
    ["Slow queue", known("queue", `${z.queueLength} people`)],
    ["Walking speed", known("speed", walking(z))],
    ["In / out", known("flow", `${Math.round(z.inflowPerMin)} / ${Math.round(z.outflowPerMin)} per min`)],
    ["High risk expected", f ? highRisk(r.timeToRedSec) : "Not known"],
    ["Data age", known("count", age(z.dataAgeSec), "No data")],
  ];
  return <dl className="stats">{rows.map(([k, v]) => <div key={k}><dt>{k}</dt><dd className="num">{v}</dd></div>)}</dl>;
}

function DensityChart({ live, z, f }: { live: LiveState; z: ZoneState; f?: ZoneForecast }) {
  const c = COLORS[useStore((s) => s.palette)], red = live.analytics!.bands?.[z.zoneId]?.red ?? 4, now = live.simTimeMs / 1000;
  const data: { t: number; density?: number; low?: number; high?: number }[] = live.history.filter((h) => h.t > now - 120).map((h) => ({ t: h.t, density: h.zones[z.zoneId] }));
  if (f && data.length) {
    Object.assign(data[data.length - 1], { low: z.densityLocal, high: z.densityLocal });
    for (const h of f.horizons) data.push({ t: now + h.horizonSec, low: h.low, high: h.high });
  }
  return (
    <div className="chart"><ResponsiveContainer width="100%" height="100%"><LineChart data={data} margin={{ top: 6, right: 8, left: -22, bottom: 0 }}>
      <CartesianGrid stroke="#2a343c" vertical={false} />
      <XAxis dataKey="t" type="number" domain={["dataMin", "dataMax"]} tickFormatter={(t) => clock(t * 1000)} tick={{ fill: "#a9b6bf", fontSize: 10 }} stroke="#3d4a54" />
      <YAxis domain={[0, 8]} ticks={[0, 2, 4, 6, 8]} tick={{ fill: "#a9b6bf", fontSize: 10 }} stroke="#3d4a54" />
      <ReferenceLine y={red} stroke={c.red} strokeDasharray="4 3" label={{ value: "high risk", fill: "#c3ced6", fontSize: 10, position: "insideTopLeft" }} />
      <Line dataKey="density" stroke="#f2f6f8" strokeWidth={2} dot={false} isAnimationActive={false} />
      <Line dataKey="high" stroke="#9fc4da" strokeDasharray="5 3" dot={false} isAnimationActive={false} connectNulls />
      <Line dataKey="low" stroke="#9fc4da" strokeDasharray="2 3" dot={false} isAnimationActive={false} connectNulls />
    </LineChart></ResponsiveContainer></div>
  );
}

function ForecastTable({ f, trendOnly }: { f: ZoneForecast; trendOnly: boolean }) {
  return <>
    <table><thead><tr><th>In</th><th>Predicted</th><th>Range</th><th>Level</th></tr></thead><tbody>{f.horizons.map((h) => (
      <tr key={h.horizonSec}><td className="num">{h.horizonSec} s</td><td className="num">{perM2(predicted(h))}/m²</td><td className="num">{perM2(h.low)} to {perM2(h.high)}</td><td><LevelTag level={h.level} /></td></tr>))}</tbody></table>
    <p className="dim">{f.mainCause && `${causeText(f.mainCause)}. `}Confidence {Math.round(f.confidence * 100)}%. {trendOnly ? "Uses the recent trend only, because entry and exit are not counted." : "Uses the recent trend and the balance of people entering and leaving."}</p>
  </>;
}

function AssignedExits({ live, venue, zone }: { live: LiveState; venue: Venue; zone: string }) {
  const mine = planWith(live, "active")?.assignments.filter((x) => x.zoneId === zone) ?? [];
  return <>
    <h3>Assigned exits</h3>
    {mine.length ? <ul className="plain">{mine.map((m) => <li key={m.exitId}><span>{venue.exits.find((e) => e.id === m.exitId)?.name}</span><span className="num">{Math.round(m.share * 100)}%</span></li>)}</ul> : <p className="dim">No active guidance. People use the nearest exit they know.</p>}
  </>;
}
