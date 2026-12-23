import { patch } from "../api";
import { useStore, type Layers } from "../store";
import type { Venue } from "../types";
import CountForm from "./CountForm";
import { clock, isCounted, type LiveState } from "./model";

type Control = (action: string, speed?: number) => void;
const LAYERS: [keyof Layers, string][] = [["zones", "Zone levels"], ["heat", "Density heatmap"], ["people", "People"], ["routes", "Routes"], ["hazards", "Hazards"], ["staff", "Stewards"], ["blueprint", "Blueprint"]];
const COUNTED_LAYERS = ["zones", "heat", "blueprint"]; // counts have no positions to draw

/** The left column of a live run. */
export default function RunControls({ live, venue, operator, control }: { live: LiveState; venue: Venue; operator: boolean; control: Control }) {
  const { layers, set, closeRun } = useStore();
  const counted = isCounted(live.run), manual = live.run?.source === "manual";
  return (
    <aside className="left" aria-label="Run controls">
      <section>
        <h2>{manual ? "Counting" : counted ? "Playback" : "Simulation"}</h2>
        {live.run?.autoApprove && <p className="flag">Demo mode: plans are approved automatically.</p>}
        {manual ? <div className="buttons"><button onClick={() => control("finish")} disabled={!operator || live.status === "completed"}>End counting</button></div>
          : <Playback live={live} operator={operator} control={control} />}
      </section>
      {manual && <section><CountForm live={live} venue={venue} off={!operator || live.status !== "running"} /></section>}
      <section>
        <h2>Map layers</h2>
        {LAYERS.filter(([k]) => !counted || COUNTED_LAYERS.includes(k)).map(([k, name]) => <label key={k} className="check"><input type="checkbox" checked={layers[k]} onChange={(e) => set({ layers: { ...layers, [k]: e.target.checked } })} /> {name}</label>)}
      </section>
      {!counted && <section className="grow"><h2>Active incidents</h2><Incidents live={live} venue={venue} operator={operator} /></section>}
      <section><button className="quiet" onClick={closeRun}>Leave this run</button></section>
    </aside>
  );
}

function Playback({ live, operator, control }: { live: LiveState; operator: boolean; control: Control }) {
  const running = live.status === "running", done = live.status === "completed";
  return <>
    <div className="buttons">
      {running ? <button onClick={() => control("pause")} disabled={!operator}>Pause</button>
        : <button className="primary" onClick={() => control("start")} disabled={!operator || done}>{live.simTimeMs ? "Resume" : "Start"}</button>}
      <button onClick={() => control("step")} disabled={!operator || running || done} title="Advance one second (.)">Step 1 s</button>
      <button onClick={() => control("reset")} disabled={!operator}>Reset</button>
    </div>
    <div className="seg" role="group" aria-label="Speed">{[1, 2, 5].map((s) => (
      <button key={s} aria-pressed={live.speed === s} onClick={() => control("speed", s)} disabled={!operator}>{s}×</button>))}</div>
  </>;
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
