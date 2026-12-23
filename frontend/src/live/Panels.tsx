import { useState } from "react";
import { CartesianGrid, Line, LineChart, ReferenceLine, ResponsiveContainer, XAxis, YAxis } from "recharts";
import { patch, post } from "../api";
import { COLORS, LevelIcon, LevelTag } from "../components/ui";
import { useStore } from "../store";
import type { Venue } from "../types";
import { alertHistory, causeText, clock, duration, perM2, planWith, predicted, sortedAlerts, type LiveState } from "./model";

export function AlertList({ live, operator }: { live: LiveState; operator: boolean }) {
  const { runId, say, set } = useStore();
  const alerts = sortedAlerts(live), past = alertHistory(live);
  const change = (zone: string) => live.forecasts[zone]?.changePerMin ?? 0;
  return <>
    {!alerts.length && <p className="dim">No open alerts.</p>}
    <ul className="alerts">{alerts.map((a) => (
      <li key={a.id} className={a.status}>
        <div className="head"><LevelIcon level={a.level} /><button className="link" disabled={!a.zoneId} onClick={() => set({ zone: a.zoneId })}>{a.title}</button>
          {a.status === "open" ? <button className="small" disabled={!operator} aria-label={`Acknowledge: ${a.title}`} onClick={() => post(`/runs/${runId}/alerts/${a.id}/ack`).catch((e) => say(e.message, true))}>Acknowledge</button> : <span className="dim">Acknowledged{a.acknowledgedBy && ` by ${a.acknowledgedBy}`}</span>}</div>
        {Math.abs(change(a.zoneId)) >= 0.1 && <p>Density is {change(a.zoneId) > 0 ? "increasing" : "falling"} by {Math.abs(change(a.zoneId)).toFixed(1)}/m² per minute.</p>}
        {[...a.reasons].sort((x, y) => Number(y.code === a.cause) - Number(x.code === a.cause)).slice(0, 3).map((r) => <p key={r.code}>{r.code === a.cause && <strong>Main reason: </strong>}{r.text}</p>)}
        <p className="dim">Since {clock(a.openedMs)}{a.predicted ? `, forecast, ${Math.round(a.confidence * 100)}% confidence` : ""}{a.count > 1 ? `, seen ${a.count} times` : ""}</p>
      </li>))}</ul>
    {past.length > 0 && <details><summary>Alert history ({past.length})</summary><ul className="alerts">{past.slice(0, 100).map((a) => (
      <li key={a.id}><div className="head"><LevelIcon level={a.level} /><span>{a.title}</span></div>
        <p className="dim">{clock(a.openedMs)} to {clock(a.resolvedMs ?? a.lastMs)}, {a.acknowledgedBy ? `acknowledged by ${a.acknowledgedBy}` : "not acknowledged"}{a.escalated && ", escalated"}</p></li>))}</ul></details>}
  </>;
}

export function ZonePanel({ live, venue, zone }: { live: LiveState; venue: Venue; zone: string }) {
  const { set, palette } = useStore();
  const a = live.analytics!, z = a.state.zones.find((x) => x.zoneId === zone), r = a.risk.find((x) => x.zoneId === zone), f = live.forecasts[zone];
  const info = venue.zones.find((x) => x.id === zone)!;
  const c = COLORS[palette];
  if (!z || !r) return null;
  const red = a.bands?.[zone]?.red ?? 4, lacks = (k: (typeof z.notMeasured)[number]) => z.notMeasured.includes(k), none = "Not measured";
  const now = live.simTimeMs / 1000;
  const data: { t: number; density?: number; low?: number; high?: number }[] = live.history.filter((h) => h.t > now - 120).map((h) => ({ t: h.t, density: h.zones[zone] }));
  if (f && data.length) {
    Object.assign(data[data.length - 1], { low: z.densityLocal, high: z.densityLocal });
    for (const h of f.horizons) data.push({ t: now + h.horizonSec, low: h.low, high: h.high });
  }
  const plan = planWith(live, "active"), mine = plan?.assignments.filter((x) => x.zoneId === zone) ?? [];
  const stat = (k: string, v: string) => <div><dt>{k}</dt><dd className="num">{v}</dd></div>;
  return (
    <section className="grow" aria-label={info.name}>
      <div className="head"><h2>{info.name}</h2><button className="small" onClick={() => set({ zone: null })}>Back to alerts</button></div>
      <p><LevelTag level={r.level} /> <span className="dim">score {Math.round(r.score)}, {r.profile} thresholds, {Math.round(r.confidence * 100)}% data confidence</span></p>
      <dl className="stats">
        {stat("People", lacks("count") ? "Not counted yet" : String(z.count))}{stat("Densest spot", lacks("hotspot") ? none : `${z.densityLocal.toFixed(1)}/m²`)}{stat("Average density", lacks("count") ? none : `${z.densityAvg.toFixed(1)}/m²`)}
        {stat("95% of people feel under", live.run?.source !== "simulation" ? none : `${z.densityP95.toFixed(1)}/m²`)}{stat("Density change", f ? `${f.changePerMin > 0 ? "+" : ""}${f.changePerMin.toFixed(1)}/m² per min` : "Not known")}{stat("Slow queue", lacks("queue") ? none : `${z.queueLength} people`)}
        {stat("Walking speed", lacks("speed") ? none : z.movingShare > 0.05 ? `${z.avgSpeed.toFixed(2)} m/s` : "Standing")}{stat("In / out", lacks("flow") ? none : `${Math.round(z.inflowPerMin)} / ${Math.round(z.outflowPerMin)} per min`)}{stat("High risk expected", !f ? "Not known" : r.timeToRedSec === null ? "Not within 2 min" : r.timeToRedSec === 0 ? "Now" : `In ${duration(r.timeToRedSec)}`)}{stat("Data age", lacks("count") ? "No data" : z.dataAgeSec < 1 ? "Live" : duration(z.dataAgeSec))}
      </dl>
      <h3>Local density: last 2 minutes and forecast range</h3>
      <div className="chart"><ResponsiveContainer width="100%" height="100%"><LineChart data={data} margin={{ top: 6, right: 8, left: -22, bottom: 0 }}>
        <CartesianGrid stroke="#2a343c" vertical={false} />
        <XAxis dataKey="t" type="number" domain={["dataMin", "dataMax"]} tickFormatter={(t) => clock(t * 1000)} tick={{ fill: "#a9b6bf", fontSize: 10 }} stroke="#3d4a54" />
        <YAxis domain={[0, 8]} ticks={[0, 2, 4, 6, 8]} tick={{ fill: "#a9b6bf", fontSize: 10 }} stroke="#3d4a54" />
        <ReferenceLine y={red} stroke={c.red} strokeDasharray="4 3" label={{ value: "high risk", fill: "#c3ced6", fontSize: 10, position: "insideTopLeft" }} />
        <Line dataKey="density" stroke="#f2f6f8" strokeWidth={2} dot={false} isAnimationActive={false} />
        <Line dataKey="high" stroke="#9fc4da" strokeDasharray="5 3" dot={false} isAnimationActive={false} connectNulls />
        <Line dataKey="low" stroke="#9fc4da" strokeDasharray="2 3" dot={false} isAnimationActive={false} connectNulls />
      </LineChart></ResponsiveContainer></div>
      {f && <><table><thead><tr><th>In</th><th>Predicted</th><th>Range</th><th>Level</th></tr></thead><tbody>{f.horizons.map((h) => (
        <tr key={h.horizonSec}><td className="num">{h.horizonSec} s</td><td className="num">{perM2(predicted(h))}/m²</td><td className="num">{perM2(h.low)} to {perM2(h.high)}</td><td><LevelTag level={h.level} /></td></tr>))}</tbody></table>
        <p className="dim">{f.mainCause && `${causeText(f.mainCause)}. `}Confidence {Math.round(f.confidence * 100)}%. {lacks("flow") ? "Uses the recent trend only, because entry and exit are not counted." : "Uses the recent trend and the balance of people entering and leaving."}</p></>}
      <h3>Why</h3>
      {r.reasons.length ? <ul className="plain">{r.reasons.map((x) => <li key={x.code + x.text}><span>{x.text}</span><code>{x.code}</code></li>)}</ul> : <p className="dim">Nothing unusual.</p>}
      {live.run?.source === "simulation" && <><h3>Assigned exits</h3>
      {mine.length ? <ul className="plain">{mine.map((m) => <li key={m.exitId}><span>{venue.exits.find((e) => e.id === m.exitId)?.name}</span><span className="num">{Math.round(m.share * 100)}%</span></li>)}</ul> : <p className="dim">No active guidance. People use the nearest exit they know.</p>}</>}
    </section>
  );
}

export function StaffBoard({ live, operator }: { live: LiveState; operator: boolean }) {
  const { runId, say } = useStore();
  const next = { suggested: "assigned", assigned: "arrived", arrived: "done", done: "done" } as const;
  const verb = { suggested: "Assign", assigned: "Mark arrived", arrived: "Mark done", done: "" };
  if (!live.staff.length) return <p className="dim">No positions suggested yet. Suggestions appear as queues and hotspots form.</p>;
  return <><p className="dim">Demo stewards only. Nobody is contacted.</p><ul className="alerts">{live.staff.map((s, i) => (
    <li key={s.id} className={s.status === "done" ? "acknowledged" : ""}><div className="head"><span>{s.text}</span>
      {verb[s.status] && <button className="small" disabled={!operator} onClick={() => patch(`/runs/${runId}/staff/${s.id}`, { status: next[s.status], steward: s.steward || `Demo steward ${i + 1}` }).catch((e) => say(e.message, true))}>{verb[s.status]}</button>}</div>
      <p className="dim">{s.status}{s.steward && `, ${s.steward}`}</p></li>))}</ul></>;
}

const LANG: Record<string, string> = { en: "English", hi: "हिन्दी", mr: "मराठी" };
export function AnnouncementList({ live, venue }: { live: LiveState; venue: Venue }) {
  const [lang, setLang] = useState("en");
  const first = live.announcements[0];
  if (!first) return <p className="dim">Messages are prepared when you approve a plan. CrowdSafe logs them and sends nothing.</p>;
  return (
    <>
      <div className="seg" role="group" aria-label="Language">{Object.keys(first.texts).map((l) => <button key={l} aria-pressed={lang === l} onClick={() => setLang(l)}>{LANG[l] ?? l}</button>)}</div>
      <p className="dim">Logged, not sent.{!first.reviewed[lang] && " This wording still needs review by a fluent speaker."}</p>
      <ul className="alerts">{live.announcements.map((a) => <li key={a.id} lang={lang}><p>{a.texts[lang]}</p><p className="dim" lang="en">{venue.zones.find((z) => z.id === a.zoneId)?.name}</p></li>)}</ul>
    </>
  );
}
