import { useState } from "react";
import { CartesianGrid, Line, LineChart, ReferenceLine, ResponsiveContainer, XAxis, YAxis } from "recharts";
import { patch, post } from "../api";
import { COLORS, LevelIcon, LevelTag } from "../components/ui";
import { useStore } from "../store";
import type { Venue } from "../types";
import { clock, duration, planWith, sortedAlerts, type LiveState } from "./model";

export function AlertList({ live, operator }: { live: LiveState; operator: boolean }) {
  const { runId, say, set } = useStore();
  const alerts = sortedAlerts(live);
  if (!alerts.length) return <p className="dim">No open alerts.</p>;
  return (
    <ul className="alerts">{alerts.map((a) => (
      <li key={a.id} className={a.status}>
        <div className="head"><LevelIcon level={a.level} /><button className="link" disabled={!a.zoneId} onClick={() => set({ zone: a.zoneId })}>{a.title}</button>
          {a.status === "open" ? <button className="small" disabled={!operator} aria-label={`Acknowledge: ${a.title}`} onClick={() => post(`/runs/${runId}/alerts/${a.id}/ack`).catch((e) => say(e.message, true))}>Acknowledge</button> : <span className="dim">Acknowledged</span>}</div>
        {a.reasons.slice(0, 3).map((r) => <p key={r.code}>{r.text}</p>)}
        <p className="dim">Since {clock(a.openedMs)}{a.predicted ? `, forecast, ${Math.round(a.confidence * 100)}% confidence` : ""}{a.count > 1 ? `, seen ${a.count} times` : ""}</p>
      </li>))}</ul>
  );
}

export function ZonePanel({ live, venue, zone }: { live: LiveState; venue: Venue; zone: string }) {
  const { set, palette } = useStore();
  const a = live.analytics!, z = a.state.zones.find((x) => x.zoneId === zone), r = a.risk.find((x) => x.zoneId === zone), f = live.forecasts[zone];
  const info = venue.zones.find((x) => x.id === zone)!;
  const c = COLORS[palette];
  if (!z || !r) return null;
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
        {stat("People", String(z.count))}{stat("Local density", `${z.densityLocal.toFixed(1)}/m²`)}{stat("Average density", `${z.densityAvg.toFixed(1)}/m²`)}
        {stat("Walking speed", z.movingShare > 0.05 ? `${z.avgSpeed.toFixed(2)} m/s` : "Standing")}{stat("In / out", `${Math.round(z.inflowPerMin)} / ${Math.round(z.outflowPerMin)} per min`)}{stat("Red expected", r.timeToRedSec === null ? "Not within 2 min" : r.timeToRedSec === 0 ? "Now" : `In ${duration(r.timeToRedSec)}`)}
      </dl>
      <h3>Local density: last 2 minutes and forecast range</h3>
      <div className="chart"><ResponsiveContainer width="100%" height="100%"><LineChart data={data} margin={{ top: 6, right: 8, left: -22, bottom: 0 }}>
        <CartesianGrid stroke="#2a343c" vertical={false} />
        <XAxis dataKey="t" type="number" domain={["dataMin", "dataMax"]} tickFormatter={(t) => clock(t * 1000)} tick={{ fill: "#a9b6bf", fontSize: 10 }} stroke="#3d4a54" />
        <YAxis domain={[0, 8]} ticks={[0, 2, 4, 6, 8]} tick={{ fill: "#a9b6bf", fontSize: 10 }} stroke="#3d4a54" />
        <ReferenceLine y={4} stroke={c.red} strokeDasharray="4 3" label={{ value: "default red level", fill: "#c3ced6", fontSize: 10, position: "insideTopLeft" }} />
        <Line dataKey="density" stroke="#f2f6f8" strokeWidth={2} dot={false} isAnimationActive={false} />
        <Line dataKey="high" stroke="#9fc4da" strokeDasharray="5 3" dot={false} isAnimationActive={false} connectNulls />
        <Line dataKey="low" stroke="#9fc4da" strokeDasharray="2 3" dot={false} isAnimationActive={false} connectNulls />
      </LineChart></ResponsiveContainer></div>
      {f && <p className="dim">Forecast confidence {Math.round(f.confidence * 100)}%. The trend and flow-balance methods set the range.</p>}
      <h3>Why</h3>
      {r.reasons.length ? <ul className="plain">{r.reasons.map((x) => <li key={x.code + x.text}><span>{x.text}</span><code>{x.code}</code></li>)}</ul> : <p className="dim">Nothing unusual.</p>}
      <h3>Assigned exits</h3>
      {mine.length ? <ul className="plain">{mine.map((m) => <li key={m.exitId}><span>{venue.exits.find((e) => e.id === m.exitId)?.name}</span><span className="num">{Math.round(m.share * 100)}%</span></li>)}</ul> : <p className="dim">No active guidance. People use the nearest exit they know.</p>}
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
