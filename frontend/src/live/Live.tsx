import { useEffect, useMemo, useState } from "react";
import { get, patch, post } from "../api";
import MapCanvas, { type P } from "../components/MapCanvas";
import { can, Empty, Failed, Loading, useLoad } from "../components/ui";
import { frames, useStore, type Layers } from "../store";
import type { Run, Scenario, Venue } from "../types";
import { AlertList, AnnouncementList, StaffBoard, ZonePanel } from "./Panels";
import Decision from "./Decision";
import ScenarioForm from "./ScenarioForm";
import IncidentMenu, { type Placing } from "./IncidentMenu";
import CountForm from "./CountForm";
import CountStarter from "./CountStarter";
import { clock, countLabels, densityLevels, duration, isCounted, outlook, perM2, planWith, type LiveState } from "./model";
import { MapView, OutlookList } from "./Outlook";
import Timeline from "./Timeline";

const subscribe = (cb: () => void) => { frames.listeners.add(cb); return () => { frames.listeners.delete(cb); }; };
const frame = () => frames.current;

export default function Live() {
  const runId = useStore((s) => s.runId);
  return runId ? <Operations /> : <Starter />;
}

function Starter() {
  const { venueId, user, set, openRun, say } = useStore();
  const venues = useLoad(() => get<{ id: string; name: string }[]>("/venues"), []);
  const list = useLoad(() => get<Scenario[]>(`/scenarios?venueId=${venueId}`), [venueId]);
  const runs = useLoad(() => get<any[]>("/runs"), []);
  const [strategy, setStrategy] = useState<"optimized" | "baseline">("optimized");
  const [auto, setAuto] = useState(false);
  const [busy, setBusy] = useState("");
  const [making, setMaking] = useState<Venue | null>(null);
  const start = async (s: Scenario) => {
    setBusy(s.id);
    try {
      const run = await post<Run>("/runs", { scenarioId: s.id, strategy, autoApprove: auto });
      openRun(run.id, await get<Venue>(`/venues/${s.venueId}`));
    } catch (e: any) { say(e.message, true); } finally { setBusy(""); }
  };
  if (list.error) return <Failed error={list.error} retry={list.reload} />;
  if (!list.data || !venues.data) return <Loading what="Loading scenarios" />;
  const active = (runs.data ?? []).filter((r) => r.active && r.run.status !== "completed");
  return (
    <div className="page">
      <h1>Choose a scenario to run</h1>
      <div className="row">
        <label>Venue <select value={venueId} onChange={(e) => set({ venueId: e.target.value })}>
          {venues.data.map((v) => <option key={v.id} value={v.id}>{v.name}</option>)}</select></label>
        <label>Strategy <select value={strategy} onChange={(e) => setStrategy(e.target.value as any)}>
          <option value="optimized">With CrowdSafe guidance</option><option value="baseline">Baseline, no guidance</option></select></label>
        <label className="check"><input type="checkbox" checked={auto} onChange={(e) => setAuto(e.target.checked)} /> Demo mode: approve plans automatically</label>
        <button disabled={!can(user?.role, "operator")} onClick={() => get<Venue>(`/venues/${venueId}`).then(setMaking).catch((e) => say(e.message, true))}>New scenario</button>
      </div>
      {active.length > 0 && <section><h2>Runs in progress</h2>{active.map((r) => (
        <button key={r.run.id} className="listrow" onClick={async () => { const full = await get<any>(`/runs/${r.run.id}`); openRun(r.run.id, full.venue); }}>
          <strong>{r.scenarioName}</strong><span>{r.run.status}, started {new Date(r.run.createdAt).toLocaleTimeString()}</span></button>))}</section>}
      {!can(user?.role, "operator") && <p>Viewers can watch runs. Sign in as an operator to start one.</p>}
      {list.data.length === 0 && <Empty title="This venue has no scenarios yet.">Choose "New scenario" to make one.</Empty>}
      {making && <ScenarioForm venue={making} onClose={() => setMaking(null)} onSaved={() => { setMaking(null); list.reload(); }} />}
      <div className="scenarios">
        {list.data.map((s) => (
          <article key={s.id}>
            <h3>{s.name}</h3>
            <p>{s.description}</p>
            <p className="dim">{(s.crowdSize + s.arrivals.count).toLocaleString("en-IN")} people, seed {s.seed}</p>
            {s.expectedObservations.length > 0 && <details><summary>What to expect</summary><ul>{s.expectedObservations.map((o) => <li key={o}>{o}</li>)}</ul></details>}
            <button className="primary" disabled={!!busy || !can(user?.role, "operator")} onClick={() => start(s)}>{busy === s.id ? "Preparing" : "Open this run"}</button>
          </article>
        ))}
      </div>
      <CountStarter />
    </div>
  );
}

function useClock() {
  const [now, set] = useState(Date.now());
  useEffect(() => { const t = setInterval(() => set(Date.now()), 500); return () => clearInterval(t); }, []);
  return now;
}

const LAYERS: [keyof Layers, string][] = [["zones", "Zone levels"], ["heat", "Density heatmap"], ["people", "People"], ["routes", "Routes"], ["hazards", "Hazards"], ["staff", "Stewards"], ["blueprint", "Blueprint"]];

function Operations() {
  const { venue, live, link, heardAt, layers, set, zone, horizon, runId, user, say, closeRun } = useStore();
  const now = useClock();
  const [placing, setPlacing] = useState<Placing | null>(null);
  const [tab, setTab] = useState<"alerts" | "forecast" | "staff" | "messages">("alerts");
  const operator = can(user?.role, "operator");
  const control = (action: string, speed?: number) => post(`/runs/${runId}/control`, { action, speed }).catch((e) => say(e.message, true));

  useEffect(() => {
    const key = (e: KeyboardEvent) => {
      if (e.key === "Escape") setPlacing(null);
      if (!operator || (e.target as HTMLElement).closest("input,select,textarea,button,dialog,summary")) return;
      if (e.code === "Space") { e.preventDefault(); control(live.status === "running" ? "pause" : "start"); }
      if (e.key === ".") control("step");
    };
    addEventListener("keydown", key);
    return () => removeEventListener("keydown", key);
  });

  const a = live.analytics;
  const levels = useMemo(() => Object.fromEntries((a?.risk ?? []).map((r) => [r.zoneId, r.level])), [a]);
  const counts = useMemo(() => Object.fromEntries((a?.state.zones ?? []).map((z) => [z.zoneId, z.count])), [a]);
  const hotspots = useMemo(() => Object.fromEntries((a?.state.zones ?? []).map((z) => [z.zoneId, z.hotspotM as P | null])), [a]);
  const counted = isCounted(live.run), manual = live.run?.source === "manual";
  // Counts have no positions and a forecast is per zone, so both colour whole zones instead of drawing detail nobody knows.
  const ahead = useMemo(() => (horizon ? outlook(live).map((o) => [o.zoneId, o.steps.find((s) => s.sec === horizon)] as const) : []), [live.analytics, live.forecasts, horizon]);
  const aheadLevels = useMemo(() => Object.fromEntries(ahead.map(([z, s]) => [z, s?.level ?? "unknown"] as const)), [ahead]);
  const details = horizon ? Object.fromEntries(ahead.map(([z, s]) => [z, s ? `${perM2(s.density)}/m² predicted` : "no forecast"]))
    : counted && a ? countLabels(a) : undefined;
  if (!venue || !a) return <Loading what={link === "lost" ? "Reconnecting" : "Preparing the run. The first start can take up to a minute."} />;

  const age = heardAt ? (now - heardAt) / 1000 : 0;
  const stale = age > 3 && live.status !== "completed";
  const active = planWith(live, "active"), proposed = planWith(live, "proposed");
  const shown = proposed ?? active;
  const before = proposed ? active : live.previousPlanId ? live.plans[live.previousPlanId] : null;
  const escalated = Object.values(live.alerts).find((x) => x.escalated && x.status === "open");
  return (
    <div className="ops">
      {escalated && <Escalation title={escalated.title} onAck={() => post(`/runs/${runId}/alerts/${escalated.id}/ack`).catch((e) => say(e.message, true))} can={operator} />}
      <aside className="left" aria-label="Run controls">
        <section>
          <h2>{manual ? "Counting" : counted ? "Playback" : "Simulation"}</h2>
          {live.run?.autoApprove && <p className="flag">Demo mode: plans are approved automatically.</p>}
          {manual ? <div className="buttons"><button onClick={() => control("finish")} disabled={!operator || live.status === "completed"}>End counting</button></div> : <><div className="buttons">
            {live.status === "running" ? <button onClick={() => control("pause")} disabled={!operator}>Pause</button>
              : <button className="primary" onClick={() => control("start")} disabled={!operator || live.status === "completed"}>{live.simTimeMs ? "Resume" : "Start"}</button>}
            <button onClick={() => control("step")} disabled={!operator || live.status === "running" || live.status === "completed"} title="Advance one second (.)">Step 1 s</button>
            <button onClick={() => control("reset")} disabled={!operator}>Reset</button>
          </div>
          <div className="seg" role="group" aria-label="Speed">{[1, 2, 5].map((s) => (
            <button key={s} aria-pressed={live.speed === s} onClick={() => control("speed", s)} disabled={!operator}>{s}×</button>))}</div></>}
        </section>
        {manual && <section><CountForm live={live} venue={venue} off={!operator || live.status !== "running"} /></section>}
        <section>
          <h2>Map layers</h2>
          {LAYERS.filter(([k]) => !counted || ["zones", "heat", "blueprint"].includes(k)).map(([k, name]) => <label key={k} className="check"><input type="checkbox" checked={layers[k]} onChange={(e) => set({ layers: { ...layers, [k]: e.target.checked } })} /> {name}</label>)}
        </section>
        {!counted && <section className="grow"><h2>Active incidents</h2><Incidents live={live} venue={venue} operator={operator} /></section>}
        <section><button className="quiet" onClick={closeRun}>Leave this run</button></section>
      </aside>
      <main className="centre">
        <div className="mapbar">
          <span className="sim">{manual ? "COUNTED BY HAND" : counted ? "COUNTS FROM A FILE" : "SIMULATION"}</span>
          <span>{venue.name}</span>
          {!counted && <span>{a.phase === "egress" ? "Evacuation" : "During the event"}</span>}
          <strong className="num" data-testid="clock">{clock(live.simTimeMs)}</strong>
          <span className="dim">{live.status}</span>
          <span className={link === "open" && !stale ? "ok" : "warn"} role="status">{link === "open" && !stale ? "Connected" : link === "lost" ? "Reconnecting" : "No data"}</span>
          <span className="spacer" />
          {!counted && <IncidentMenu venue={venue} exits={a.state.exits} phase={a.phase} disabled={!operator || live.status === "completed"} placing={placing} setPlacing={setPlacing} />}
        </div>
        <MapView live={live} layers={layers} positions={!counted} />
        <div className={stale ? "mapwrap stale" : "mapwrap"}>
          <MapCanvas venue={venue} layers={layers} frame={horizon ? undefined : frame} subscribe={subscribe} levels={horizon ? aheadLevels : levels} counts={counts} hotspots={horizon ? undefined : hotspots}
            shade={horizon ? aheadLevels : counted ? densityLevels(a) : undefined} details={details} scale={a.scale?.moving}
            exits={a.state.exits} incidents={Object.values(live.incidents)} obstacles={live.obstacles} routes={shown?.assignments} oldRoutes={before?.assignments}
            staff={live.staff} corridor={live.corridorM} selected={zone} onZone={(z) => set({ zone: z })} onPoint={placing?.place}
            label={`Map of ${venue.name}. ${a.metrics.remaining} people inside. ${a.metrics.redZones} zones need action.`} />
          {horizon > 0 && !placing && <div className="forecasttag" role="status"><strong>FORECAST</strong> {horizon} s ahead of {clock(live.simTimeMs)}. An estimate for whole zones, not for exact spots.</div>}
          {placing && <div className="hint" role="status">{placing.hint} <button onClick={() => setPlacing(null)}>Cancel</button></div>}
          {stale && <div className="staletag" role="alert"><strong>Data stale</strong> Last update {Math.round(age)} s ago. Do not rely on this view.</div>}
          {!counted && live.run?.strategy === "baseline" && <div className="corner">Baseline run: no guidance is offered.</div>}
        </div>
        <Strip live={live} />
        <Timeline items={live.timeline} now={live.simTimeMs} end={live.simTimeMs} />
      </main>
      <aside className="right" aria-label="Decisions and alerts">
        {!counted && <Decision live={live} venue={venue} />}
        {zone ? <ZonePanel live={live} venue={venue} zone={zone} /> : (
          <section className="grow">
            <div className="tabs" role="tablist">{([["alerts", "Alerts"], ["forecast", "Forecast"], ["staff", "Stewards"], ["messages", "Messages"]] as const).filter(([k]) => !counted || k === "alerts" || k === "forecast").map(([k, n]) => (
              <button key={k} role="tab" aria-selected={tab === k} onClick={() => setTab(k)}>{n}</button>))}</div>
            {tab === "alerts" ? <AlertList live={live} operator={operator} /> : tab === "forecast" ? <OutlookList live={live} venue={venue} /> : tab === "staff" ? <StaffBoard live={live} operator={operator} /> : <AnnouncementList live={live} venue={venue} />}
          </section>)}
      </aside>
    </div>
  );
}

function Escalation({ title, onAck, can: ok }: { title: string; onAck: () => void; can: boolean }) {
  useEffect(() => {
    let ctx: AudioContext | null = null;
    const beep = () => {
      try {
        ctx ??= new AudioContext();
        for (const t of [0, 0.25]) {
          const o = ctx.createOscillator(), g = ctx.createGain();
          o.frequency.value = 880;
          g.gain.value = 0.08;
          o.connect(g).connect(ctx.destination);
          o.start(ctx.currentTime + t);
          o.stop(ctx.currentTime + t + 0.15);
        }
      } catch { /* no audio device: the banner stays */ }
    };
    beep();
    const t = setInterval(beep, 4000);
    return () => { clearInterval(t); ctx?.close(); };
  }, []);
  return <div className="escalation" role="alert"><strong>Critical alert not acknowledged.</strong> {title}<button onClick={onAck} disabled={!ok}>Acknowledge</button></div>;
}

function Incidents({ live, venue, operator }: { live: LiveState; venue: Venue; operator: boolean }) {
  const { runId, say } = useStore();
  const rows = Object.values(live.incidents).filter((i) => i.active);
  const name = (id: string) => [...venue.exits, ...venue.obstacles].find((x) => x.id === id)?.name ?? "";
  if (!rows.length) return <p className="dim">None reported.</p>;
  return <ul className="plain">{rows.map((i) => (
    <li key={i.id}><span>{{ exit_blocked: "Blocked", exit_restricted: "Partly blocked", exit_open: "Opened", fire: "Fire or smoke", stage_surge: "Stage surge", medical: "Medical", barrier_failure: "Barrier failure", severe_weather: "Severe weather", egress_start: "" }[i.type]} {name(i.targetId)} <span className="dim">{clock(i.startMs)}</span></span>
      <button className="small" disabled={!operator || live.status === "completed"} onClick={() => patch(`/runs/${runId}/incidents/${i.id}`, { clear: true }, true).catch((e) => say(e.message, true))}>Clear</button></li>))}</ul>;
}

function Strip({ live }: { live: LiveState }) {
  const a = live.analytics!, m = a.metrics;
  const busiest = [...a.state.exits].sort((x, y) => y.queueLength - x.queueLength)[0];
  const venue = useStore((s) => s.venue)!;
  const cell = (label: string, value: string, sub = "") => <div><dt>{label}</dt><dd className="num">{value}{sub && <small> {sub}</small>}</dd></div>;
  if (isCounted(live.run)) {
    const missing = a.risk.filter((r) => r.level === "unknown").length;
    return <dl className="strip">{cell("People counted", m.remaining.toLocaleString("en-IN"))}{cell("Peak density so far", m.peakDensity.toFixed(1), "per m²")}{cell("Zones at high risk", String(m.redZones))}{cell("Zones without recent data", String(missing), `of ${a.risk.length}`)}</dl>;
  }
  return (
    <dl className="strip">
      {cell("People inside", m.remaining.toLocaleString("en-IN"), m.outsideQueue ? `${m.outsideQueue} waiting outside` : `of ${m.total.toLocaleString("en-IN")}`)}
      {cell("Estimated clearance", a.phase === "egress" ? duration(m.clearanceSec) : "Not evacuating")}
      {cell("Peak density so far", m.peakDensity.toFixed(1), "per m²")}
      {cell("Zones at high risk", String(m.redZones))}
      {cell("Longest exit queue", busiest?.queueLength ? String(busiest.queueLength) : "None", busiest?.queueLength ? venue.exits.find((e) => e.id === busiest.exitId)?.name.replace(/\s*\(.*/, "") : "")}
      {cell("Reduced mobility inside", String(m.reducedMobilityRemaining))}
    </dl>
  );
}
