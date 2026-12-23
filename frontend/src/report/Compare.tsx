import { useEffect, useState } from "react";
import { CartesianGrid, Legend, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { get, post } from "../api";
import { can, Empty, Failed, Loading, useLoad } from "../components/ui";
import { useStore } from "../store";
import type { Metrics, Scenario } from "../types";

interface Stat { median: number | null; min: number | null; max: number | null; n: number }
interface Doc {
  id: string; status: string; scenarioName: string; seeds: number[]; approvalDelaySec: number; done: number; total: number; error: string; engineVersion: string;
  pairs: { seed: number; baseline: Metrics; optimized: Metrics }[];
  summary: null | { seeds: number; verdict: string[]; metrics: Record<string, { baseline: Stat; optimized: Stat; wins: { baseline: number; optimized: number; tie: number } }> };
}
const ROWS: [string, string, (x: number) => string][] = [
  ["evacuationTimeSec", "Total evacuation time", (x) => `${(x / 60).toFixed(1)} min`], ["t95Sec", "Time for 95% to leave", (x) => `${(x / 60).toFixed(1)} min`],
  ["reducedMobilityClearanceSec", "Reduced-mobility clearance", (x) => `${(x / 60).toFixed(1)} min`], ["peakLocalDensity", "Peak local density", (x) => `${x.toFixed(1)}/m²`],
  ["personSecRed", "Time spent at high-risk density", (x) => `${Math.round(x / 60).toLocaleString("en-IN")} person-min`], ["personSecCritical", "Time spent in critical density", (x) => `${Math.round(x / 60).toLocaleString("en-IN")} person-min`],
  ["notEvacuated", "People not evacuated", (x) => String(x)],
];

export default function Compare() {
  const { venueId, user, say } = useStore();
  const list = useLoad(() => get<Scenario[]>(`/scenarios?venueId=${venueId}`), [venueId]);
  const past = useLoad(() => get<Past[]>("/comparisons"), []);
  const [scenario, setScenario] = useState("blocked-exit");
  const [seeds, setSeeds] = useState(10);
  const [doc, setDoc] = useState<Doc | null>(null);
  const [error, setError] = useState("");
  useEffect(() => {
    if (doc?.status !== "running") return;
    const t = setTimeout(() => get<Doc>(`/comparisons/${doc.id}`).then(setDoc).catch((e) => setError(e.message)), 1500);
    return () => clearTimeout(t);
  }, [doc]);
  const usable = (list.data ?? []).filter((s) => s.egressStartSec !== null);
  const chosen = (usable.find((s) => s.id === scenario) ?? usable[0])?.id ?? "";
  const run = () => { setError(""); post<Doc>("/comparisons", { scenarioId: chosen, seeds, firstSeed: 42 }).then(setDoc).catch((e) => say(e.message, true)); };
  const open = (id: string) => get<Doc>(`/comparisons/${id}`).then(setDoc).catch((e) => setError(e.message));
  if (list.error) return <Failed error={list.error} retry={list.reload} />;
  return (
    <div className="page">
      <h1>Baseline against CrowdSafe guidance</h1>
      <p>Both sides use the same people, reaction delays, incidents and seeds. The baseline walks to the nearest exit and turns back only after finding it closed. Guidance starts after a 10 s approval delay.</p>
      <div className="row"><label>Scenario <select value={chosen} onChange={(e) => setScenario(e.target.value)}>{usable.map((x) => <option key={x.id} value={x.id}>{x.name}</option>)}</select></label>
        <label>Paired seeds <input type="number" min={1} max={30} value={seeds} onChange={(e) => setSeeds(Math.max(1, Math.min(30, Number(e.target.value) || 1)))} /></label>
        <button className="primary" disabled={!chosen || doc?.status === "running" || !can(user?.role, "operator")} onClick={run}>Run comparison</button>
        <Earlier list={past.data ?? []} open={open} /></div>
      {seeds < 10 && <p className="warn">Use at least 10 seeds before you draw conclusions.</p>}
      {error && <Failed error={error} />}
      {doc ? <Outcome doc={doc} retry={run} /> : <Empty title="No comparison open.">Choose a scenario and run it, or open an earlier one.</Empty>}
    </div>
  );
}

interface Past { id: string; scenarioName: string; status: string; createdAt: string }
function Earlier({ list, open }: { list: Past[]; open: (id: string) => void }) {
  if (!list.length) return null;
  return <label>Earlier comparisons <select value="" onChange={(e) => e.target.value && open(e.target.value)}><option value="">Open</option>{list.map((p) => <option key={p.id} value={p.id}>{p.scenarioName}, {new Date(p.createdAt).toLocaleString()}, {p.status}</option>)}</select></label>;
}

/** Whatever there is to show: an error, the progress or the finished table. */
function Outcome({ doc, retry }: { doc: Doc; retry: () => void }) {
  if (doc.status === "failed") return <Failed error={doc.error} retry={retry} />;
  if (doc.summary) return <Summary doc={doc} s={doc.summary} />;
  return doc.status === "running" ? <><Loading what={`${doc.done} of ${doc.total} runs finished. A full set takes several minutes.`} /><progress max={doc.total} value={doc.done} /></> : null;
}

const inTens = (x: number | null) => (x === null ? null : Math.round(x / 6) / 10); // seconds to minutes with one decimal

function Summary({ doc, s }: { doc: Doc; s: NonNullable<Doc["summary"]> }) {
  return <>
    <h2>{doc.scenarioName}, {s.seeds} paired seeds</h2>
    <ul className="verdicts">{s.verdict.map((v) => <li key={v} className={v.startsWith("Caution") ? "warn" : ""}>{v}</li>)}</ul>
    <table className="compare"><thead><tr><th>Measure, median and range</th><th>Baseline</th><th>With guidance</th><th>Seeds where each did better</th></tr></thead><tbody>{ROWS.map(([k, n, f]) => {
      const m = s.metrics[k], cell = (x: Stat) => x.median === null ? "Never finished" : <>{f(x.median)} <small>{f(x.min!)} to {f(x.max!)}{x.n < s.seeds && `, ${x.n} of ${s.seeds} finished`}</small></>;
      return <tr key={k}><td>{n}</td><td className="num">{cell(m.baseline)}</td><td className="num">{cell(m.optimized)}</td><td className="num">baseline {m.wins.baseline}, guidance {m.wins.optimized}, tie {m.wins.tie}</td></tr>;
    })}</tbody></table>
    <div className="two">{([["evacuationTimeSec", "Total evacuation time by seed (min)"], ["personSecRed", "Time at high-risk density by seed (person-min)"]] as const).map(([k, n]) => (
      <figure key={k}><figcaption>{n}</figcaption><ResponsiveContainer width="100%" height={220}><LineChart data={doc.pairs.map((p) => ({ seed: p.seed, b: inTens(p.baseline[k]), o: inTens(p.optimized[k]) }))} margin={{ top: 8, right: 16, left: 0, bottom: 4 }}>
        <CartesianGrid stroke="#2a343c" vertical={false} /><XAxis dataKey="seed" tick={{ fill: "#a9b6bf", fontSize: 11 }} stroke="#3d4a54" /><YAxis width={52} domain={[0, "auto"]} tick={{ fill: "#a9b6bf", fontSize: 11 }} stroke="#3d4a54" /><Tooltip contentStyle={{ background: "#12181d", border: "1px solid #3d4a54" }} labelFormatter={(x) => `Seed ${x}`} /><Legend wrapperStyle={{ fontSize: 12 }} />
        <Line dataKey="b" name="Baseline" stroke="#f3b562" strokeWidth={0} dot={{ r: 5, fill: "#f3b562", strokeWidth: 0 }} isAnimationActive={false} legendType="circle" /><Line dataKey="o" name="With guidance" stroke="#7fc4e8" strokeWidth={0} dot={{ r: 5, fill: "#12181d", stroke: "#7fc4e8", strokeWidth: 2.5 }} isAnimationActive={false} legendType="circle" />
      </LineChart></ResponsiveContainer></figure>))}</div>
    <p className="dim">Simulation results from engine {doc.engineVersion}. They do not predict a real event.</p>
  </>;
}
