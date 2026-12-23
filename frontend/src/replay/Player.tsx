import { useEffect, useMemo, useState } from "react";
import { get, post } from "../api";
import MapCanvas from "../components/MapCanvas";
import { can, Failed, Loading, useLoad } from "../components/ui";
import { clock, countLabels, densityLevels, duration, isCounted, strategyName, timelineFrom, type Analytics, type TimelineItem } from "../live/model";
import Timeline from "../live/Timeline";
import { useStore } from "../store";
import type { AuditEntry, EvacuationPlan, Metrics, Run, Scenario, Venue } from "../types";
import useFrames, { type Stored } from "./useFrames";

interface Full { run: Run; venue: Venue; scenario: Scenario; metrics: Metrics | null }
interface Event { type: string; simTimeMs: number; payload: any }

function timelineOf(events: Event[], log: AuditEntry[]): TimelineItem[] {
  const notes = log.filter((a) => a.action === "note").map((a): TimelineItem => ({ ms: a.simTimeMs, kind: "decision", text: `Note: ${a.reason}` }));
  return [...events.map((e) => timelineFrom(e.type, e.payload, e.simTimeMs)).filter((x) => x !== null), ...notes].sort((a, b) => a.ms - b.ms);
}

/** The evacuation plan in force at a moment. */
function planAt(events: Event[], t: number): EvacuationPlan | null {
  const past = events.filter((e) => e.type === "plan_active" && e.simTimeMs <= t && e.payload.kind === "evacuation").at(-1);
  return past?.payload.status === "active" ? past.payload : null;
}

export default function Player({ id, back }: { id: string; back: () => void }) {
  const full = useLoad(() => get<Full>(`/runs/${id}`), [id]);
  const events = useLoad(() => get<Event[]>(`/runs/${id}/events`), [id]);
  const log = useLoad(() => get<AuditEntry[]>(`/runs/${id}/audit-log`), [id]);
  const [t, setT] = useState(1000);
  const [play, setPlay] = useState(false);
  const [speed, setSpeed] = useState(5);
  const { current, last, error, map, has, retry } = useFrames(id, t);
  useEffect(() => {
    if (!play) return;
    const i = setInterval(() => setT((x) => { if (x >= last) { setPlay(false); return x; } return has(x + 1000) || x + 1000 > last ? x + 1000 : x; }), 1000 / speed);
    return () => clearInterval(i);
  }, [play, speed, last]);
  const items = useMemo(() => timelineOf(events.data ?? [], log.data ?? []), [events.data, log.data]);
  const plan = useMemo(() => planAt(events.data ?? [], t), [events.data, t]);
  if (full.error || error) return <Failed error={full.error || error} retry={() => { full.reload(); retry(); }} />;
  if (!full.data) return <Loading what="Loading replay" />;
  const { venue, scenario, run, metrics } = full.data, counted = isCounted(run);
  const seek = (ms: number) => setT(Math.max(1000, Math.min(last, Math.round(ms / 1000) * 1000)));
  return (
    <div className="ops replay">
      <main className="centre">
        <div className="mapbar"><button onClick={back}>All runs</button><span className="sim">REPLAY</span><strong>{scenario.name}</strong><span className="dim">{strategyName(run)}{!counted && `, seed ${run.seed}`}</span><strong className="num">{clock(t)}</strong><span className="dim">of {clock(last)}</span>
          <span className="spacer" /><button className="primary" disabled={!last} onClick={() => { if (t >= last) setT(1000); setPlay(!play); }}>{play ? "Pause" : "Play"}</button>
          <div className="seg" role="group" aria-label="Replay speed">{[1, 5, 10].map((s) => <button key={s} aria-pressed={speed === s} onClick={() => setSpeed(s)}>{s}×</button>)}</div></div>
        <ReplayMap venue={venue} counted={counted} map={map} current={current} plan={plan} label={`Replay of ${scenario.name} at ${clock(t)}`} />
        {current && <Strip a={current.analytics} counted={counted} />}
        <Timeline items={items} now={t} end={last} onSeek={seek} />
      </main>
      <aside className="right" aria-label="Report and decision log">
        <Report run={run} venue={venue} scenario={scenario} metrics={metrics} />
        <NoteForm id={id} t={t} added={log.reload} />
        <section className="grow"><h2>Decision log</h2>{!log.data ? <Loading /> : <ul className="log">{log.data.map((e) => (
          <li key={e.id} className={e.simTimeMs > t ? "later" : ""}><button className="link num" onClick={() => seek(e.simTimeMs)}>{clock(e.simTimeMs)}</button><span>{e.action.replace(/_/g, " ")} {e.objectId && <code>{e.objectId}</code>}<br /><span className="dim">{e.userId}{e.reason && `: ${e.reason}`}</span></span></li>))}</ul>}</section>
      </aside>
    </div>
  );
}

function ReplayMap({ venue, counted, map, current, plan, label }: { venue: Venue; counted: boolean; map: ReturnType<typeof useFrames>["map"]; current?: Stored; plan: EvacuationPlan | null; label: string }) {
  const layers = useStore((s) => s.layers), a = current?.analytics;
  const zones = a && {
    levels: Object.fromEntries(a.risk.map((r) => [r.zoneId, r.level])), counts: Object.fromEntries(a.state.zones.map((z) => [z.zoneId, z.count])),
    exits: a.state.exits, scale: a.scale?.moving, ...(counted && { details: countLabels(a), shade: densityLevels(a) }),
  };
  return (
    <div className="mapwrap">
      <MapCanvas venue={venue} layers={layers} {...map} {...zones} incidents={current?.incidents} routes={plan?.assignments} label={label} />
      {!current && <div className="hint">Loading frames</div>}
    </div>
  );
}

function Strip({ a, counted }: { a: Analytics; counted: boolean }) {
  return <dl className="strip"><div><dt>{counted ? "People counted" : "People inside"}</dt><dd className="num">{a.metrics.remaining.toLocaleString("en-IN")}</dd></div>{!counted && <div><dt>Estimated clearance</dt><dd className="num">{duration(a.metrics.clearanceSec)}</dd></div>}<div><dt>Peak density so far</dt><dd className="num">{a.metrics.peakDensity.toFixed(1)}<small> per m²</small></dd></div><div><dt>Zones at high risk</dt><dd className="num">{a.metrics.redZones}</dd></div></dl>;
}

function Report({ run, venue, scenario, metrics }: Full) {
  const { user, say, openRun, set } = useStore(), counted = isCounted(run), file = `/api/v1/runs/${run.id}/report?format=`;
  const rerun = async () => {
    try {
      const r = await post<Run>("/runs", { scenarioId: scenario.id, strategy: run.strategy, seed: run.seed, autoApprove: run.autoApprove });
      openRun(r.id, await get<Venue>(`/venues/${venue.id}`));
      set({ screen: "live" });
    } catch (e: any) { say(e.message, true); }
  };
  return (
    <section><h2>Report</h2>
      {metrics ? <dl className="stats"><div><dt>Evacuated</dt><dd className="num">{metrics.evacuated} of {metrics.total}</dd></div><div><dt>Total time</dt><dd className="num">{duration(metrics.evacuationTimeSec)}</dd></div><div><dt>95% out</dt><dd className="num">{duration(metrics.t95Sec)}</dd></div><div><dt>Peak density</dt><dd className="num">{metrics.peakLocalDensity.toFixed(1)}/m²</dd></div></dl> : <p className="dim">{counted ? "This run watched real counts, so it has no evacuation results." : "This run has not finished."} The report covers what is stored so far.</p>}
      <div className="buttons"><a className="button primary" href={`${file}pdf`}>Download PDF</a><a className="button" href={`${file}json`}>Download JSON</a>{!counted && <button disabled={!can(user?.role, "operator")} onClick={rerun}>Run again, same seed</button>}</div></section>
  );
}

function NoteForm({ id, t, added }: { id: string; t: number; added: () => void }) {
  const { user, say } = useStore(), off = !can(user?.role, "operator");
  const [note, setNote] = useState("");
  const annotate = () => post(`/runs/${id}/notes`, { simTimeMs: t, text: note }).then(() => { setNote(""); added(); say("Note added to the audit log."); }).catch((e) => say(e.message, true));
  return <section><h2>Add a note at {clock(t)}</h2><form className="row" onSubmit={(e) => { e.preventDefault(); annotate(); }}><input aria-label="Note" required maxLength={500} value={note} onChange={(e) => setNote(e.target.value)} disabled={off} /><button disabled={off}>Add note</button></form></section>;
}
