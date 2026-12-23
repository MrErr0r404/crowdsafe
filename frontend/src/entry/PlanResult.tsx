import { useState } from "react";
import { CartesianGrid, Legend, Line, LineChart, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { post } from "../api";
import { can, Failed, LevelTag, Loading, Verdict, type Level } from "../components/ui";
import { useStore } from "../store";
import type { EntryPlan } from "../types";
import { clockAfter } from "./model";

export interface Result {
  result: string; slowAtMin: number | null; pauseAtMin: number | null; lastInMin: number; outsideAtStart: number;
  gates: { entranceId: string; name: string; lanes: number; lanesNeeded: number; people: number; maxWaitMin: number; maxQueue: number; peakAtMin: number; queueHolds: number | null }[];
  zones: { zoneId: string; name: string; people: number; capacity: number; slowAtMin: number | null; pauseAtMin: number | null }[];
  findings: { result: string; title: string; detail: string; fix: string }[];
  cases: { label: string; maxWaitMin: number; maxQueue: number; lanes: number; lanesNeeded: number; ok: boolean }[];
  series: { t: number; queue: number; inside: number }[];
}
interface Check { fromMin: number; toMin: number; people: number; zones: { zoneId: string; name: string; level: Level; density: number; reasons: string[] }[] }
const n = (x: number) => x.toLocaleString("en-IN");
const wait = (m: number) => (m < 0.5 ? "Under 1 min" : `${Math.round(m)} min`);

type At = (minutes: number) => string;
interface Props { venueId: string; plan: EntryPlan; busy: boolean; setBusy: (b: string) => void }

/** The answer: gates, queues, what-ifs and when to pause entry. */
export default function PlanResult({ venueId, plan, opens, res, busy, setBusy }: Props & { opens: string; res: Result }) {
  const at: At = (m) => clockAfter(opens, m), time = (m: number | null) => (m === null ? "Not needed" : at(m));
  return <>
    <Headline res={res} at={at} />
    {res.findings.length > 0 ? <table><thead><tr><th>Result</th><th>Check</th><th>Detail</th><th>Suggested fix</th></tr></thead><tbody>{res.findings.map((x) => <tr key={x.title}><td><Verdict r={x.result} /></td><td>{x.title}</td><td>{x.detail}</td><td>{x.fix}</td></tr>)}</tbody></table> : <p className="ok">The queues stay inside your limits and every zone keeps some room.</p>}
    <h2>Each gate</h2>
    <table><thead><tr><th>Gate</th><th>Lanes needed</th><th>Lanes open</th><th>Longest wait</th><th>Longest queue</th><th>At</th><th>Queue space holds</th></tr></thead><tbody>{res.gates.map((g) => (
      <tr key={g.entranceId}><td>{g.name}</td><td className="num"><strong>{g.lanesNeeded}</strong></td><td className="num">{g.lanes}</td><td className="num">{wait(g.maxWaitMin)}</td><td className="num">{n(g.maxQueue)}</td><td className="num">{g.maxQueue ? at(g.peakAtMin) : ""}</td><td className="num">{g.queueHolds === null ? "Not known" : n(g.queueHolds)}</td></tr>))}</tbody></table>
    <QueueChart res={res} opens={opens} startsAt={plan.durationMin} />
    <h2>What if</h2>
    {res.pauseAtMin !== null && <p className="warn">These rows only look at the queues outside. Entry would still have to pause because the venue fills up.</p>}
    <table><thead><tr><th>Situation</th><th>Longest wait</th><th>Longest queue</th><th>Lanes needed</th><th>Queue within your limits</th></tr></thead><tbody>{res.cases.map((c) => (
      <tr key={c.label}><td>{c.label}</td><td className="num">{wait(c.maxWaitMin)}</td><td className="num">{n(c.maxQueue)}</td><td className="num">{c.lanesNeeded}</td><td><Verdict r={c.ok ? "pass" : "fail"} /></td></tr>))}</tbody></table>
    <h2>Inside the venue</h2>
    <table><thead><tr><th>Zone</th><th>People coming</th><th>Capacity</th><th>Slow entry from</th><th>Pause entry at</th></tr></thead><tbody>{res.zones.map((z) => (
      <tr key={z.zoneId}><td>{z.name}</td><td className="num">{n(z.people)}</td><td className="num">{n(z.capacity)}</td><td className="num">{time(z.slowAtMin)}</td><td className="num">{time(z.pauseAtMin)}</td></tr>))}</tbody></table>
    <CrowdCheck venueId={venueId} plan={plan} at={at} busy={busy} setBusy={setBusy} />
    <p className="dim">These are estimates. They assume people arrive as you described and each lane keeps its speed. Time a real lane for 10 minutes before you rely on them.</p>
  </>;
}

function Headline({ res, at }: { res: Result; at: At }) {
  const worst = res.cases[0];
  return (
    <dl className="strip big">
      <div><dt>Result</dt><dd><Verdict r={res.result} /></dd></div><div><dt>Lanes needed</dt><dd className="num">{worst.lanesNeeded}<small> you have {worst.lanes}</small></dd></div>
      <div><dt>Longest wait</dt><dd className="num">{wait(worst.maxWaitMin)}</dd></div><div><dt>Longest queue</dt><dd className="num">{n(worst.maxQueue)}<small> people</small></dd></div>
      <div><dt>{res.pauseAtMin === null ? "Last person in" : "Pause entry"}</dt><dd className="num">{at(res.pauseAtMin ?? res.lastInMin)}</dd></div>
    </dl>
  );
}

function QueueChart({ res, opens, startsAt }: { res: Result; opens: string; startsAt: number }) {
  const at: At = (m) => clockAfter(opens, m);
  return (
    <figure><figcaption>People waiting outside and people inside{res.pauseAtMin !== null && ", if entry did not pause"}</figcaption><ResponsiveContainer width="100%" height={240}><LineChart data={res.series} margin={{ top: 18, right: 24, left: 0, bottom: 4 }}>
      <CartesianGrid stroke="#2a343c" vertical={false} /><XAxis dataKey="t" type="number" domain={[0, "dataMax"]} tickFormatter={at} tick={{ fill: "#a9b6bf", fontSize: 11 }} stroke="#3d4a54" /><YAxis width={56} tick={{ fill: "#a9b6bf", fontSize: 11 }} stroke="#3d4a54" />
      <Tooltip contentStyle={{ background: "#12181d", border: "1px solid #3d4a54" }} labelFormatter={(x) => at(Number(x))} /><Legend wrapperStyle={{ fontSize: 12 }} />
      <ReferenceLine x={startsAt} stroke="#a9b6bf" strokeDasharray="3 3" label={{ value: "Event starts", fill: "#a9b6bf", fontSize: 11, position: "top" }} />{res.pauseAtMin !== null && <ReferenceLine x={res.pauseAtMin} stroke="#ffd9a6" label={{ value: "Pause", fill: "#ffd9a6", fontSize: 11, position: "top" }} />}
      <Line dataKey="queue" name="Waiting outside" stroke="#f3b562" strokeWidth={2} dot={false} isAnimationActive={false} /><Line dataKey="inside" name="Inside" stroke="#7fc4e8" strokeDasharray="7 3" strokeWidth={2} dot={false} isAnimationActive={false} />
    </LineChart></ResponsiveContainer></figure>
  );
}

/** Plays the fullest minutes in the simulator, which can find a crush that totals per zone hide. */
function CrowdCheck({ venueId, plan, at, busy, setBusy }: Props & { at: At }) {
  const user = useStore((s) => s.user);
  const [check, setCheck] = useState<Check | null>(null);
  const [running, setRunning] = useState(false);
  const [error, setError] = useState("");
  const simulate = async () => {
    setBusy("check");
    setRunning(true);
    setError("");
    try { setCheck(await post<Check>(`/venues/${venueId}/entry-plan/simulate`, plan)); } catch (e: any) { setError(e.message); } finally { setBusy(""); setRunning(false); }
  };
  return <>
    <p>A zone can be under its capacity and still have a dangerous crush in one spot. The simulator plays the fullest five minutes to look for that.</p>
    <div className="buttons"><button disabled={busy || !can(user?.role, "operator")} onClick={simulate}>{running ? "Simulating" : "Check crowding in the simulator"}</button></div>
    {error && <Failed error={error} />}
    {running && <Loading what="Playing the fullest minutes three times. This can take a few minutes for a large crowd." />}
    {check && !busy && <><h2>Crowding from {at(check.fromMin)} to {at(check.toMin)} <span className="sim">SIMULATED</span></h2>
      <table><thead><tr><th>Zone</th><th>Worst level</th><th>Densest spot</th><th>Why</th></tr></thead><tbody>{check.zones.map((z) => <tr key={z.zoneId}><td>{z.name}</td><td><LevelTag level={z.level} /></td><td className="num">{z.density.toFixed(1)}/m²</td><td>{z.reasons.join(" ")}</td></tr>)}</tbody></table>
      <p className="dim">The worst of three runs with {n(check.people)} people.</p>
      <p className="dim">Zones on the way in can crowd too. Simulated people who stand still do not step aside, so crowding where walkers meet them may be overstated.</p></>}
  </>;
}
