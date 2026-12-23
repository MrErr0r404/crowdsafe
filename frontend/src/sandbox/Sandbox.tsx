import { useState } from "react";
import { CartesianGrid, Legend, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { post } from "../api";
import { SERIES } from "../components/chart";
import { can, Empty, Failed, Loading } from "../components/ui";
import { clock, duration, isCounted, planWith, type Analytics, type LiveState } from "../live/model";
import { useStore } from "../store";
import type { EvacuationPlan, Venue } from "../types";

interface Outcome {
  label: string; note: string; action: { type: string; planId?: string }; evacuated: number; remaining: number; peakDensity: number; personSecRed: number; personSecCritical: number;
  outsideQueue: number; remainingClearanceSec: number | null; series: { t: number; remaining: number; peak: number }[];
}
interface Choice { key: string; label: string; body: object }
const DASH = ["", "7 3", "2 3", "9 3 2 3"];

interface Result { results: Outcome[]; computeSec: number; at: number; horizonSec: number }

/** The actions that make sense in the run's present state. */
function choicesFor(a: Analytics, venue: Venue, plan: EvacuationPlan | null): Choice[] {
  const during = a.phase === "event";
  const exits = a.state.exits.map((e): Choice => {
    const name = venue.exits.find((x) => x.id === e.exitId)!.name.replace(/\s*\(.*/, "");
    return ["blocked", "reserve"].includes(e.status) ? { key: `o${e.exitId}`, label: `Reopen ${name}`, body: { type: "open_exit", exitId: e.exitId } }
      : { key: `b${e.exitId}`, label: `${name} becomes blocked`, body: { type: "block_exit", exitId: e.exitId } };
  });
  return [
    ...(plan ? [{ key: "plan", label: `Approve plan ${plan.id}`, body: { type: "approve_plan", planId: plan.id } }] : []),
    ...(during ? [{ key: "start", label: "Start evacuation, no guidance", body: { type: "start_evacuation" } }] : []),
    { key: "phased", label: during ? "Start a phased evacuation" : "Phased evacuation", body: { type: "phased_plan" } },
    ...(during && venue.entrances.length ? [{ key: "half", label: "Halve entry", body: { type: "limit_inflow", factor: 0.5 } }, { key: "hold", label: "Hold entry", body: { type: "limit_inflow", factor: 0 } }] : []),
    ...exits,
  ];
}

export default function Sandbox() {
  const { runId, live, venue, set } = useStore();
  if (!runId || !venue || !live.analytics) return <div className="page"><h1>What-if sandbox</h1><Empty title="No run is open.">The sandbox copies a live run and tries actions on the copy. <button onClick={() => set({ screen: "live" })}>Go to live operations</button></Empty></div>;
  if (isCounted(live.run)) return <div className="page"><h1>What-if sandbox</h1><Empty title="This run shows real counts.">Actions can only be tried on a simulated run.</Empty></div>;
  return <Trial live={live} a={live.analytics} venue={venue} />;
}

function Trial({ live, a, venue }: { live: LiveState; a: Analytics; venue: Venue }) {
  const { runId, user } = useStore();
  const [on, setOn] = useState<string[] | null>(null);
  const [result, setResult] = useState<Result | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const plan = planWith(live, "proposed");
  const choices = choicesFor(a, venue, plan);
  const picked = (on ?? (plan ? ["plan", "phased"] : ["phased"])).filter((k) => choices.some((c) => c.key === k));
  const run = async () => {
    setBusy(true);
    setError("");
    try {
      const r = await post<any>(`/runs/${runId}/what-if`, { horizonSec: 120, actions: choices.filter((c) => picked.includes(c.key)).map((c) => ({ ...c.body, label: c.label })) });
      setResult({ ...r, at: live.simTimeMs });
    } catch (e: any) { setError(e.message); } finally { setBusy(false); }
  };
  return (
    <div className="page">
      <h1>What-if sandbox <span className="sim">SIMULATED</span></h1>
      <p>Copies the live run as it is now and plays the next 120 s for each action. The live run is never changed.</p>
      <fieldset className="choices"><legend>Compare "Do nothing" with up to three actions</legend>{choices.map((c) => (
        <label key={c.key} className="check"><input type="checkbox" checked={picked.includes(c.key)} disabled={!picked.includes(c.key) && picked.length >= 3} onChange={(e) => setOn(e.target.checked ? [...picked, c.key] : picked.filter((k) => k !== c.key))} /> {c.label}</label>))}</fieldset>
      <div className="buttons"><button className="primary" disabled={busy || !picked.length || !can(user?.role, "operator") || live.status === "completed"} onClick={run}>{busy ? "Simulating" : "Run the comparison"}</button>
        {plan && result && <ApproveTested plan={plan} result={result} />}</div>
      {error && <Failed error={error} retry={run} />}
      {busy && <Loading what="Playing out each action" />}
      {result && !busy && <Outcomes result={result} />}
    </div>
  );
}

/** Offered only for the exact plan that was tried. */
function ApproveTested({ plan, result }: { plan: EvacuationPlan; result: Result }) {
  const { runId, user, say, set } = useStore();
  const tested = result.results.find((r) => r.action.type === "approve_plan" && r.action.planId === plan.id);
  const approve = () => post(`/runs/${runId}/plans/${plan.id}/decision`, { decision: "approve", version: plan.version, reason: "Tested in the sandbox" }, true).then(() => { say("Plan approved and active."); set({ screen: "live" }); }).catch((e) => say(e.message, true));
  if (!tested) return null;
  return <button disabled={plan.scope === "full" && !can(user?.role, "supervisor")} onClick={approve}>Approve plan {plan.id}</button>;
}

const ROWS: [string, (o: Outcome) => number, (o: Outcome) => string][] = [
  ["People still inside", (o) => o.remaining, (o) => o.remaining.toLocaleString("en-IN")],
  ["Highest local density", (o) => o.peakDensity, (o) => `${o.peakDensity.toFixed(1)}/m²`],
  ["Time spent at high-risk density", (o) => o.personSecRed, (o) => `${o.personSecRed.toLocaleString("en-IN")} person-s`],
  ["Time spent in critical density", (o) => o.personSecCritical, (o) => `${o.personSecCritical.toLocaleString("en-IN")} person-s`],
  ["Estimated time to clear after that", (o) => o.remainingClearanceSec ?? (o.remaining ? 1e9 : 0), (o) => (o.remaining ? duration(o.remainingClearanceSec) : "Clear")],
  ["Waiting outside", (o) => o.outsideQueue, (o) => String(o.outsideQueue)],
];

function Outcomes({ result }: { result: Result }) {
  const best = (f: (o: Outcome) => number) => Math.min(...result.results.map(f));
  return <>
    <h2>Outcome 120 s after {clock(result.at)}</h2>
    <table className="compare"><thead><tr><th />{result.results.map((r, i) => <th key={i}><svg width="26" height="6" aria-hidden="true"><line x1="0" y1="3" x2="26" y2="3" stroke={SERIES[i]} strokeWidth="3" strokeDasharray={DASH[i]} /></svg> {r.label}</th>)}</tr></thead>
      <tbody>{ROWS.map(([n, f, t]) => <tr key={n}><td>{n}</td>{result.results.map((r, i) => <td key={i} className={f(r) === best(f) && result.results.some((x) => f(x) !== f(r)) ? "num best" : "num"}>{t(r)}</td>)}</tr>)}</tbody></table>
    <p className="dim">The best value in each row is bold. Computed in {result.computeSec} s.</p>
    {result.results.filter((r) => r.note).map((r) => <p key={r.label}><strong>{r.label}:</strong> {r.note}</p>)}
    <div className="two">{([["remaining", "People inside"], ["peak", "Highest local density (people/m²)"]] as const).map(([k, n]) => (
      <figure key={k}><figcaption>{n}</figcaption><ResponsiveContainer width="100%" height={220}><LineChart margin={{ top: 8, right: 16, left: 0, bottom: 4 }}>
        <CartesianGrid stroke="#2a343c" vertical={false} /><XAxis dataKey="t" type="number" domain={[0, result.horizonSec]} unit=" s" allowDuplicatedCategory={false} tick={{ fill: "#a9b6bf", fontSize: 11 }} stroke="#3d4a54" /><YAxis width={48} tick={{ fill: "#a9b6bf", fontSize: 11 }} stroke="#3d4a54" />
        <Tooltip contentStyle={{ background: "#12181d", border: "1px solid #3d4a54" }} /><Legend wrapperStyle={{ fontSize: 12 }} />
        {result.results.map((r, i) => <Line key={i} data={r.series} dataKey={k} name={r.label} stroke={SERIES[i]} strokeDasharray={DASH[i]} strokeWidth={2} dot={false} isAnimationActive={false} />)}
      </LineChart></ResponsiveContainer></figure>))}</div>
  </>;
}
