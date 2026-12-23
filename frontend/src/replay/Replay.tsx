import { useEffect, useMemo, useRef, useState } from "react";
import { get, post } from "../api";
import MapCanvas from "../components/MapCanvas";
import { can, Empty, Failed, Loading, useLoad } from "../components/ui";
import { clock, countLabels, decodeBase64, duration, densityLevels, isCounted, parsePositions, timelineFrom, type Analytics, type Frame, type TimelineItem } from "../live/model";
import Timeline from "../live/Timeline";
import { useStore } from "../store";
import type { AuditEntry, EvacuationPlan, Incident, Metrics, Run, Scenario, Venue } from "../types";

interface Row { run: Run; scenarioName: string; venueName: string; metrics: Metrics | null; note: string; active: boolean }
interface Stored { frame: Frame; analytics: Analytics; incidents: Incident[] }
const CHUNK = 60;

export default function Replay() {
  const [id, setId] = useState("");
  const runs = useLoad(() => get<Row[]>("/runs"), [id]);
  if (id) return <Player key={id} id={id} back={() => setId("")} />;
  if (runs.error) return <Failed error={runs.error} retry={runs.reload} />;
  if (!runs.data) return <Loading what="Loading runs" />;
  const rows = runs.data.filter((r) => r.run.status !== "created");
  return (
    <div className="page"><h1>Replay and report</h1>
      {!rows.length && <Empty title="No runs to replay yet.">Start a run in Live operations. It appears here as soon as it begins.</Empty>}
      {rows.length > 0 && <table><thead><tr><th>Scenario</th><th>Started</th><th>Strategy</th><th>Seed</th><th>Status</th><th>Evacuated</th><th>Time</th><th /></tr></thead><tbody>{rows.map((r) => (
        <tr key={r.run.id}><td>{r.scenarioName}<br /><span className="dim">{r.venueName}</span></td><td>{new Date(r.run.createdAt).toLocaleString()}</td><td>{isCounted(r.run) ? "Real counts" : r.run.strategy === "baseline" ? "Baseline" : "With guidance"}</td><td className="num">{!isCounted(r.run) && r.run.seed}</td><td>{r.run.status}{r.note && <><br /><span className="dim">{r.note}</span></>}</td>
          <td className="num">{r.metrics ? `${r.metrics.evacuated} of ${r.metrics.total}` : ""}</td><td className="num">{r.metrics ? duration(r.metrics.evacuationTimeSec) : ""}</td><td><button onClick={() => setId(r.run.id)}>Open replay</button></td></tr>))}</tbody></table>}
    </div>
  );
}

function Player({ id, back }: { id: string; back: () => void }) {
  const { layers, user, say, openRun, set } = useStore();
  const full = useLoad(() => get<Row & { venue: Venue; scenario: Scenario }>(`/runs/${id}`), [id]);
  const events = useLoad(() => get<{ type: string; simTimeMs: number; payload: any }[]>(`/runs/${id}/events`), [id]);
  const log = useLoad(() => get<AuditEntry[]>(`/runs/${id}/audit-log`), [id]);
  const store = useRef(new Map<number, Stored>());
  const asked = useRef(new Set<number>());
  const [, loaded] = useState(0);
  const [last, setLast] = useState(0);
  const [t, setT] = useState(1000);
  const [play, setPlay] = useState(false);
  const [speed, setSpeed] = useState(5);
  const [error, setError] = useState("");
  const [note, setNote] = useState("");
  const listeners = useRef(new Set<() => void>());

  const fetchAt = (ms: number) => {
    const from = Math.floor(ms / 1000 / CHUNK) * CHUNK * 1000;
    if (asked.current.has(from)) return;
    asked.current.add(from);
    get<{ frames: any[]; lastMs: number }>(`/runs/${id}/frames?fromMs=${from}&limit=${CHUNK}`).then((r) => {
      for (const f of r.frames) store.current.set(f.simTimeMs, { frame: parsePositions(decodeBase64(f.positions), 0, f.simTimeMs)!, analytics: f.analytics, incidents: f.incidents });
      setLast(r.lastMs);
      loaded((x) => x + 1);
    }).catch((e) => { asked.current.delete(from); setError(e.message); });
  };
  useEffect(() => { fetchAt(t); if (t + 20000 < last) fetchAt(t + 20000); }, [t, last]);
  useEffect(() => {
    if (!play) return;
    const i = setInterval(() => setT((x) => { if (x >= last) { setPlay(false); return x; } return store.current.has(x + 1000) || x + 1000 > last ? x + 1000 : x; }), 1000 / speed);
    return () => clearInterval(i);
  }, [play, speed, last]);
  useEffect(() => { listeners.current.forEach((l) => l()); });

  const items = useMemo(() => [...(events.data ?? []).map((e) => timelineFrom(e.type, e.payload, e.simTimeMs)).filter((x): x is TimelineItem => !!x),
    ...(log.data ?? []).filter((a) => a.action === "note").map((a): TimelineItem => ({ ms: a.simTimeMs, kind: "decision", text: `Note: ${a.reason}` }))].sort((a, b) => a.ms - b.ms), [events.data, log.data]);
  const plan = useMemo(() => {
    const past = (events.data ?? []).filter((e) => e.type === "plan_active" && e.simTimeMs <= t && e.payload.kind === "evacuation").at(-1);
    return past?.payload.status === "active" ? (past.payload as EvacuationPlan) : null;
  }, [events.data, t]);
  const current = store.current.get(t);
  const ref = useRef<Frame | null>(null);
  if (current) ref.current = current.frame;
  const subscribe = useMemo(() => (cb: () => void) => { listeners.current.add(cb); return () => { listeners.current.delete(cb); }; }, []);
  const frameOf = useMemo(() => () => ref.current, []);
  if (full.error || error) return <Failed error={full.error || error} retry={() => { setError(""); full.reload(); fetchAt(t); }} />;
  if (!full.data) return <Loading what="Loading replay" />;
  const { venue, scenario, run, metrics } = full.data, a = current?.analytics, counted = isCounted(run);
  const rerun = async () => {
    try {
      const r = await post<Run>("/runs", { scenarioId: scenario.id, strategy: run.strategy, seed: run.seed, autoApprove: run.autoApprove });
      openRun(r.id, await get<Venue>(`/venues/${venue.id}`));
      set({ screen: "live" });
    } catch (e: any) { say(e.message, true); }
  };
  const annotate = () => post(`/runs/${id}/notes`, { simTimeMs: t, text: note }).then(() => { setNote(""); log.reload(); say("Note added to the audit log."); }).catch((e) => say(e.message, true));
  return (
    <div className="ops replay">
      <main className="centre">
        <div className="mapbar"><button onClick={back}>All runs</button><span className="sim">REPLAY</span><strong>{scenario.name}</strong><span className="dim">{counted ? "Real counts" : `${run.strategy === "baseline" ? "Baseline" : "With guidance"}, seed ${run.seed}`}</span><strong className="num">{clock(t)}</strong><span className="dim">of {clock(last)}</span>
          <span className="spacer" /><button className="primary" disabled={!last} onClick={() => { if (t >= last) setT(1000); setPlay(!play); }}>{play ? "Pause" : "Play"}</button>
          <div className="seg" role="group" aria-label="Replay speed">{[1, 5, 10].map((s) => <button key={s} aria-pressed={speed === s} onClick={() => setSpeed(s)}>{s}×</button>)}</div></div>
        <div className="mapwrap">
          <MapCanvas venue={venue} layers={layers} frame={frameOf} subscribe={subscribe} levels={Object.fromEntries((a?.risk ?? []).map((r) => [r.zoneId, r.level]))} counts={Object.fromEntries((a?.state.zones ?? []).map((z) => [z.zoneId, z.count]))}
            details={counted && a ? countLabels(a) : undefined} shade={counted && a ? densityLevels(a) : undefined} scale={a?.scale?.moving}
            exits={a?.state.exits} incidents={current?.incidents} routes={plan?.assignments} label={`Replay of ${scenario.name} at ${clock(t)}`} />
          {!current && <div className="hint">Loading frames</div>}
        </div>
        {a && <dl className="strip"><div><dt>{counted ? "People counted" : "People inside"}</dt><dd className="num">{a.metrics.remaining.toLocaleString("en-IN")}</dd></div>{!counted && <div><dt>Estimated clearance</dt><dd className="num">{duration(a.metrics.clearanceSec)}</dd></div>}<div><dt>Peak density so far</dt><dd className="num">{a.metrics.peakDensity.toFixed(1)}<small> per m²</small></dd></div><div><dt>Zones at high risk</dt><dd className="num">{a.metrics.redZones}</dd></div></dl>}
        <Timeline items={items} now={t} end={last} onSeek={(ms) => setT(Math.max(1000, Math.min(last, Math.round(ms / 1000) * 1000)))} />
      </main>
      <aside className="right" aria-label="Report and decision log">
        <section><h2>Report</h2>
          {metrics ? <dl className="stats"><div><dt>Evacuated</dt><dd className="num">{metrics.evacuated} of {metrics.total}</dd></div><div><dt>Total time</dt><dd className="num">{duration(metrics.evacuationTimeSec)}</dd></div><div><dt>95% out</dt><dd className="num">{duration(metrics.t95Sec)}</dd></div><div><dt>Peak density</dt><dd className="num">{metrics.peakLocalDensity.toFixed(1)}/m²</dd></div></dl> : <p className="dim">{counted ? "This run watched real counts, so it has no evacuation results." : "This run has not finished."} The report covers what is stored so far.</p>}
          <div className="buttons"><a className="button primary" href={`/api/v1/runs/${id}/report?format=pdf`}>Download PDF</a><a className="button" href={`/api/v1/runs/${id}/report?format=json`}>Download JSON</a>{!counted && <button disabled={!can(user?.role, "operator")} onClick={rerun}>Run again, same seed</button>}</div></section>
        <section><h2>Add a note at {clock(t)}</h2><form className="row" onSubmit={(e) => { e.preventDefault(); annotate(); }}><input aria-label="Note" required maxLength={500} value={note} onChange={(e) => setNote(e.target.value)} disabled={!can(user?.role, "operator")} /><button disabled={!can(user?.role, "operator")}>Add note</button></form></section>
        <section className="grow"><h2>Decision log</h2>{!log.data ? <Loading /> : <ul className="log">{log.data.map((e) => (
          <li key={e.id} className={e.simTimeMs > t ? "later" : ""}><button className="link num" onClick={() => setT(Math.max(1000, Math.min(last, Math.round(e.simTimeMs / 1000) * 1000)))}>{clock(e.simTimeMs)}</button><span>{e.action.replace(/_/g, " ")} {e.objectId && <code>{e.objectId}</code>}<br /><span className="dim">{e.userId}{e.reason && `: ${e.reason}`}</span></span></li>))}</ul>}</section>
      </aside>
    </div>
  );
}
