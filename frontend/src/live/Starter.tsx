import { useState } from "react";
import { get, post } from "../api";
import { can, Empty, Failed, Loading, useLoad } from "../components/ui";
import { useStore } from "../store";
import type { Run, Scenario, Venue } from "../types";
import CountStarter from "./CountStarter";
import ScenarioForm from "./ScenarioForm";

/** Choose what to watch: a scenario, a run in progress or real counts. */
export default function Starter() {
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
