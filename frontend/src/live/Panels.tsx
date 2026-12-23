import { useState } from "react";
import { patch, post } from "../api";
import { LevelIcon } from "../components/ui";
import { useStore } from "../store";
import type { Venue } from "../types";
import { alertHistory, clock, sortedAlerts, type LiveState } from "./model";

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
