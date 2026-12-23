import { useEffect, useState } from "react";
import { post } from "../api";
import { can, Loading } from "../components/ui";
import { useStore } from "../store";
import type { Venue } from "../types";
import Decision from "./Decision";
import IncidentMenu, { type Placing } from "./IncidentMenu";
import LiveMap from "./LiveMap";
import { clock, duration, isCounted, type LiveState } from "./model";
import { MapView, OutlookList } from "./Outlook";
import { AlertList, AnnouncementList, StaffBoard } from "./Panels";
import RunControls from "./RunControls";
import Timeline from "./Timeline";
import ZonePanel from "./ZonePanel";

/** Seconds since the server was last heard, and whether that is too long to trust the screen. */
function useAge() {
  const { heardAt, live } = useStore();
  const [now, set] = useState(Date.now());
  useEffect(() => { const t = setInterval(() => set(Date.now()), 500); return () => clearInterval(t); }, []);
  const age = heardAt ? (now - heardAt) / 1000 : 0;
  return { age, stale: age > 3 && live.status !== "completed" };
}

/** Space starts and pauses, "." steps one second, Escape stops placing an incident. */
function useShortcuts(on: boolean, running: boolean, control: (action: string) => void, cancel: () => void) {
  useEffect(() => {
    const key = (e: KeyboardEvent) => {
      if (e.key === "Escape") cancel();
      if (!on || (e.target as HTMLElement).closest("input,select,textarea,button,dialog,summary")) return;
      if (e.code === "Space") { e.preventDefault(); control(running ? "pause" : "start"); }
      if (e.key === ".") control("step");
    };
    addEventListener("keydown", key);
    return () => removeEventListener("keydown", key);
  });
}

/** One open run: controls, map and decisions. */
export default function Operations() {
  const { venue, live, link, layers, zone, runId, user, say } = useStore();
  const [placing, setPlacing] = useState<Placing | null>(null);
  const [tab, setTab] = useState<Tab>("alerts"); // kept here so that looking at a zone does not reset it
  const { age, stale } = useAge();
  const operator = can(user?.role, "operator"), a = live.analytics, counted = isCounted(live.run);
  const control = (action: string, speed?: number) => post(`/runs/${runId}/control`, { action, speed }).catch((e) => say(e.message, true));
  useShortcuts(operator, live.status === "running", control, () => setPlacing(null));
  if (!venue || !a) return <Loading what={link === "lost" ? "Reconnecting" : "Preparing the run. The first start can take up to a minute."} />;
  const escalated = Object.values(live.alerts).find((x) => x.escalated && x.status === "open");
  return (
    <div className="ops">
      {escalated && <Escalation title={escalated.title} onAck={() => post(`/runs/${runId}/alerts/${escalated.id}/ack`).catch((e) => say(e.message, true))} can={operator} />}
      <RunControls live={live} venue={venue} operator={operator} control={control} />
      <main className="centre">
        <div className="mapbar">
          <RunTitle live={live} venue={venue} stale={stale} />
          <span className="spacer" />
          {!counted && <IncidentMenu venue={venue} exits={a.state.exits} phase={a.phase} disabled={!operator || live.status === "completed"} placing={placing} setPlacing={setPlacing} />}
        </div>
        <MapView live={live} layers={layers} positions={!counted} />
        <LiveMap live={live} venue={venue} placing={placing} cancel={() => setPlacing(null)} staleSec={stale ? age : null} />
        <Strip live={live} />
        <Timeline items={live.timeline} now={live.simTimeMs} end={live.simTimeMs} />
      </main>
      <aside className="right" aria-label="Decisions and alerts">
        {!counted && <Decision live={live} venue={venue} />}
        {zone ? <ZonePanel live={live} venue={venue} zone={zone} /> : <Tabs live={live} venue={venue} operator={operator} tab={tab} setTab={setTab} />}
      </aside>
    </div>
  );
}

const SOURCE: Record<string, string> = { manual: "COUNTED BY HAND", csv: "COUNTS FROM A FILE" };
function RunTitle({ live, venue, stale }: { live: LiveState; venue: Venue; stale: boolean }) {
  const link = useStore((s) => s.link), ok = link === "open" && !stale;
  return <>
    <span className="sim">{SOURCE[live.run?.source ?? ""] ?? "SIMULATION"}</span>
    <span>{venue.name}</span>
    {!isCounted(live.run) && <span>{live.analytics!.phase === "egress" ? "Evacuation" : "During the event"}</span>}
    <strong className="num" data-testid="clock">{clock(live.simTimeMs)}</strong>
    <span className="dim">{live.status}</span>
    <span className={ok ? "ok" : "warn"} role="status">{ok ? "Connected" : link === "lost" ? "Reconnecting" : "No data"}</span>
  </>;
}

const TABS = [["alerts", "Alerts"], ["forecast", "Forecast"], ["staff", "Stewards"], ["messages", "Messages"]] as const;
type Tab = (typeof TABS)[number][0];
function Tabs({ live, venue, operator, tab, setTab }: { live: LiveState; venue: Venue; operator: boolean; tab: Tab; setTab: (t: Tab) => void }) {
  const shown = isCounted(live.run) ? TABS.slice(0, 2) : TABS; // stewards and messages belong to guidance
  return (
    <section className="grow">
      <div className="tabs" role="tablist">{shown.map(([k, n]) => (
        <button key={k} role="tab" aria-selected={tab === k} onClick={() => setTab(k)}>{n}</button>))}</div>
      {{ alerts: <AlertList live={live} operator={operator} />, forecast: <OutlookList live={live} venue={venue} />, staff: <StaffBoard live={live} operator={operator} />, messages: <AnnouncementList live={live} venue={venue} /> }[tab]}
    </section>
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
