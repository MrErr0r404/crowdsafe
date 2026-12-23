import { useEffect, useState } from "react";
import { CartesianGrid, Legend, Line, LineChart, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { get, post } from "../api";
import { can, Empty, Failed, LevelTag, Loading, useLoad, Verdict, type Level } from "../components/ui";
import { useStore } from "../store";
import type { EntryPlan, Venue } from "../types";
import { clockAfter, minutesBetween, percents, shares } from "./model";

interface Result {
  result: string; slowAtMin: number | null; pauseAtMin: number | null; lastInMin: number; outsideAtStart: number;
  gates: { entranceId: string; name: string; lanes: number; lanesNeeded: number; people: number; maxWaitMin: number; maxQueue: number; peakAtMin: number; queueHolds: number | null }[];
  zones: { zoneId: string; name: string; people: number; capacity: number; slowAtMin: number | null; pauseAtMin: number | null }[];
  findings: { result: string; title: string; detail: string; fix: string }[];
  cases: { label: string; maxWaitMin: number; maxQueue: number; lanes: number; lanesNeeded: number; ok: boolean }[];
  series: { t: number; queue: number; inside: number }[];
}
interface Check { fromMin: number; toMin: number; people: number; zones: { zoneId: string; name: string; level: Level; density: number; reasons: string[] }[] }
interface GateForm { id: string; name: string; lanes: number; share: number; space: number }
const PATTERNS: [string, number[]][] = [["Evenly", [25, 25, 25, 25]], ["Late rush", [12.5, 12.5, 37.5, 37.5]], ["Early rush", [37.5, 37.5, 12.5, 12.5]]];
const n = (x: number) => x.toLocaleString("en-IN");
const wait = (m: number) => (m < 0.5 ? "Under 1 min" : `${Math.round(m)} min`);

export default function EntryPlanner() {
  const { venueId, set, user } = useStore();
  const venues = useLoad(() => get<{ id: string; name: string }[]>("/venues"), []);
  const venue = useLoad(() => get<Venue>(`/venues/${venueId}`), [venueId]);
  const [f, setF] = useState({ people: 3000, opens: "17:00", starts: "18:00", lanePerMin: 10, maxWaitMin: 10 });
  const [quarters, setQuarters] = useState(PATTERNS[1][1]);
  const [gates, setGates] = useState<GateForm[]>([]);
  const [zones, setZones] = useState<{ id: string; name: string; share: number }[]>([]);
  const [r, setR] = useState<{ plan: EntryPlan; opens: string; result: Result } | null>(null);
  const [check, setCheck] = useState<Check | null>(null);
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  useEffect(() => {
    const v = venue.data;
    if (!v || v.id !== venueId) return;
    const split = percents(v.entrances.map(() => 1)), open = v.zones.filter((z) => z.type !== "stage" && z.type !== "restricted");
    const room = percents(open.map((z) => (z.type === "walkable" ? z.capacity || z.areaM2 : 0)));
    setGates(v.entrances.map((e, i) => ({ id: e.id, name: e.name, lanes: 3, share: split[i], space: 0 })));
    setZones(open.map((z, i) => ({ id: z.id, name: z.name, share: room[i] })));
    setR(null);
    setCheck(null);
    setError("");
  }, [venue.data, venueId]);

  const duration = minutesBetween(f.opens, f.starts);
  const gateShares = shares(gates.map((g) => g.share)), zoneShares = shares(zones.map((z) => z.share)), arrive = shares(quarters);
  const problem = duration < 5 || duration > 720 ? "The gates must open between 5 minutes and 12 hours before the event starts." : !arrive ? "The four arrival parts must total 100%."
    : !gateShares ? "The people coming to each gate must total 100%." : !gates.some((g) => g.lanes && g.share) ? "Open at least one lane." : !zoneShares ? "The people going to each zone must total 100%." : "";
  const calculate = async () => {
    setBusy("plan");
    setError("");
    setCheck(null);
    const plan: EntryPlan = {
      people: f.people, durationMin: duration, profile: arrive!, lanePerMin: f.lanePerMin, maxWaitMin: f.maxWaitMin,
      gates: gates.map((g, i) => ({ entranceId: g.id, lanes: g.lanes, share: gateShares![i], spaceM2: g.space })),
      destinations: zones.map((z, i) => ({ zoneId: z.id, share: zoneShares![i] })).filter((d) => d.share > 0),
    };
    try { setR({ plan, opens: f.opens, result: await post<Result>(`/venues/${venueId}/entry-plan`, plan) }); } catch (e: any) { setR(null); setError(e.message); } finally { setBusy(""); }
  };
  const simulate = async () => {
    setBusy("check");
    setError("");
    try { setCheck(await post<Check>(`/venues/${venueId}/entry-plan/simulate`, r!.plan)); } catch (e: any) { setError(e.message); } finally { setBusy(""); }
  };
  const gate = (i: number, p: Partial<GateForm>) => setGates(gates.map((g, k) => (k === i ? { ...g, ...p } : g)));
  const at = (m: number) => clockAfter(r!.opens, m);
  if (venues.error || venue.error) return <Failed error={venues.error || venue.error} retry={() => { venues.reload(); venue.reload(); }} />;
  if (venue.data && !venue.data.entrances.length) return <div className="page"><h1>Entry planner</h1><Empty title="This venue has no entrance."><button onClick={() => set({ screen: "editor" })}>Add one in the venue editor</button></Empty></div>;
  const res = r?.result, worst = res?.cases[0];
  return (
    <div className="page">
      <h1>Entry planner</h1>
      <p>Before an event, find out how many lanes you need, how long people wait outside and when to pause entry.</p>
      <form onSubmit={(e) => { e.preventDefault(); if (!problem) calculate(); }}>
        <div className="row">
          <label>Venue <select value={venueId} disabled={!!busy} onChange={(e) => set({ venueId: e.target.value })}>{venues.data?.map((v) => <option key={v.id} value={v.id}>{v.name}</option>)}</select></label>
          <label>People expected<input type="number" min={1} max={200000} required value={f.people} onChange={(e) => setF({ ...f, people: Number(e.target.value) })} /></label>
          <label>Gates open<input type="time" required value={f.opens} onChange={(e) => setF({ ...f, opens: e.target.value })} /></label>
          <label>Event starts<input type="time" required value={f.starts} onChange={(e) => setF({ ...f, starts: e.target.value })} /></label>
          <label>People one lane checks per minute<input type="number" min={0.5} max={60} step={0.5} required value={f.lanePerMin} onChange={(e) => setF({ ...f, lanePerMin: Number(e.target.value) })} /></label>
          <label>Longest wait you accept (min)<input type="number" min={0} max={240} required value={f.maxWaitMin} onChange={(e) => setF({ ...f, maxWaitMin: Number(e.target.value) })} /></label>
        </div>
        <fieldset className="entry"><legend>When people arrive</legend>
          <div className="buttons">{PATTERNS.map(([label, q]) => <button type="button" key={label} aria-pressed={q.every((x, i) => x === quarters[i])} onClick={() => setQuarters(q)}>{label}</button>)}</div>
          <div className="row">{quarters.map((q, i) => <label key={i}>{["First", "Second", "Third", "Last"][i]} quarter (%)<input type="number" min={0} max={100} step={0.5} required value={q} onChange={(e) => setQuarters(quarters.map((x, k) => (k === i ? Number(e.target.value) : x)))} /></label>)}</div>
        </fieldset>
        <table><thead><tr><th>Gate</th><th>Lanes open</th><th>People coming here (%)</th><th>Queuing space outside (m²), 0 if not known</th></tr></thead><tbody>{gates.map((g, i) => (
          <tr key={g.id}><td>{g.name}</td><td><input type="number" aria-label={`${g.name}, lanes`} min={0} max={100} required value={g.lanes} onChange={(e) => gate(i, { lanes: Number(e.target.value) })} /></td>
            <td><input type="number" aria-label={`${g.name}, share of people`} min={0} max={100} required value={g.share} onChange={(e) => gate(i, { share: Number(e.target.value) })} /></td>
            <td><input type="number" aria-label={`${g.name}, queuing space`} min={0} max={100000} required value={g.space} onChange={(e) => gate(i, { space: Number(e.target.value) })} /></td></tr>))}</tbody></table>
        <details><summary>Where people go inside</summary><div className="row">{zones.map((z, i) => <label key={z.id}>{z.name} (%)<input type="number" min={0} max={100} required value={z.share} onChange={(e) => setZones(zones.map((x, k) => (k === i ? { ...x, share: Number(e.target.value) } : x)))} /></label>)}</div></details>
        {problem && gates.length > 0 && <p className="warn" role="alert">{problem}</p>}
        <div className="buttons"><button className="primary" disabled={!!busy || !!problem || !gates.length}>{busy === "plan" ? "Calculating" : "Plan entry"}</button></div>
      </form>
      {error && <Failed error={error} />}
      {res && worst && r && <>
        <dl className="strip big">
          <div><dt>Result</dt><dd><Verdict r={res.result} /></dd></div><div><dt>Lanes needed</dt><dd className="num">{worst.lanesNeeded}<small> you have {worst.lanes}</small></dd></div>
          <div><dt>Longest wait</dt><dd className="num">{wait(worst.maxWaitMin)}</dd></div><div><dt>Longest queue</dt><dd className="num">{n(worst.maxQueue)}<small> people</small></dd></div>
          <div><dt>{res.pauseAtMin === null ? "Last person in" : "Pause entry"}</dt><dd className="num">{at(res.pauseAtMin ?? res.lastInMin)}</dd></div>
        </dl>
        {res.findings.length > 0 ? <table><thead><tr><th>Result</th><th>Check</th><th>Detail</th><th>Suggested fix</th></tr></thead><tbody>{res.findings.map((x) => <tr key={x.title}><td><Verdict r={x.result} /></td><td>{x.title}</td><td>{x.detail}</td><td>{x.fix}</td></tr>)}</tbody></table> : <p className="ok">The queues stay inside your limits and every zone keeps some room.</p>}
        <h2>Each gate</h2>
        <table><thead><tr><th>Gate</th><th>Lanes needed</th><th>Lanes open</th><th>Longest wait</th><th>Longest queue</th><th>At</th><th>Queue space holds</th></tr></thead><tbody>{res.gates.map((g) => (
          <tr key={g.entranceId}><td>{g.name}</td><td className="num"><strong>{g.lanesNeeded}</strong></td><td className="num">{g.lanes}</td><td className="num">{wait(g.maxWaitMin)}</td><td className="num">{n(g.maxQueue)}</td><td className="num">{g.maxQueue ? at(g.peakAtMin) : ""}</td><td className="num">{g.queueHolds === null ? "Not known" : n(g.queueHolds)}</td></tr>))}</tbody></table>
        <figure><figcaption>People waiting outside and people inside{res.pauseAtMin !== null && ", if entry did not pause"}</figcaption><ResponsiveContainer width="100%" height={240}><LineChart data={res.series} margin={{ top: 18, right: 24, left: 0, bottom: 4 }}>
          <CartesianGrid stroke="#2a343c" vertical={false} /><XAxis dataKey="t" type="number" domain={[0, "dataMax"]} tickFormatter={at} tick={{ fill: "#a9b6bf", fontSize: 11 }} stroke="#3d4a54" /><YAxis width={56} tick={{ fill: "#a9b6bf", fontSize: 11 }} stroke="#3d4a54" />
          <Tooltip contentStyle={{ background: "#12181d", border: "1px solid #3d4a54" }} labelFormatter={(x) => at(Number(x))} /><Legend wrapperStyle={{ fontSize: 12 }} />
          <ReferenceLine x={r.plan.durationMin} stroke="#a9b6bf" strokeDasharray="3 3" label={{ value: "Event starts", fill: "#a9b6bf", fontSize: 11, position: "top" }} />{res.pauseAtMin !== null && <ReferenceLine x={res.pauseAtMin} stroke="#ffd9a6" label={{ value: "Pause", fill: "#ffd9a6", fontSize: 11, position: "top" }} />}
          <Line dataKey="queue" name="Waiting outside" stroke="#f3b562" strokeWidth={2} dot={false} isAnimationActive={false} /><Line dataKey="inside" name="Inside" stroke="#7fc4e8" strokeDasharray="7 3" strokeWidth={2} dot={false} isAnimationActive={false} />
        </LineChart></ResponsiveContainer></figure>
        <h2>What if</h2>
        {res.pauseAtMin !== null && <p className="warn">These rows only look at the queues outside. Entry would still have to pause because the venue fills up.</p>}
        <table><thead><tr><th>Situation</th><th>Longest wait</th><th>Longest queue</th><th>Lanes needed</th><th>Queue within your limits</th></tr></thead><tbody>{res.cases.map((c) => (
          <tr key={c.label}><td>{c.label}</td><td className="num">{wait(c.maxWaitMin)}</td><td className="num">{n(c.maxQueue)}</td><td className="num">{c.lanesNeeded}</td><td><Verdict r={c.ok ? "pass" : "fail"} /></td></tr>))}</tbody></table>
        <h2>Inside the venue</h2>
        <table><thead><tr><th>Zone</th><th>People coming</th><th>Capacity</th><th>Slow entry from</th><th>Pause entry at</th></tr></thead><tbody>{res.zones.map((z) => (
          <tr key={z.zoneId}><td>{z.name}</td><td className="num">{n(z.people)}</td><td className="num">{n(z.capacity)}</td><td className="num">{z.slowAtMin === null ? "Not needed" : at(z.slowAtMin)}</td><td className="num">{z.pauseAtMin === null ? "Not needed" : at(z.pauseAtMin)}</td></tr>))}</tbody></table>
        <p>A zone can be under its capacity and still have a dangerous crush in one spot. The simulator plays the fullest five minutes to look for that.</p>
        <div className="buttons"><button disabled={!!busy || !can(user?.role, "operator")} onClick={simulate}>{busy === "check" ? "Simulating" : "Check crowding in the simulator"}</button></div>
        {busy === "check" && <Loading what="Playing the fullest minutes three times. This can take a few minutes for a large crowd." />}
        {check && !busy && <><h2>Crowding from {at(check.fromMin)} to {at(check.toMin)} <span className="sim">SIMULATED</span></h2>
          <table><thead><tr><th>Zone</th><th>Worst level</th><th>Densest spot</th><th>Why</th></tr></thead><tbody>{check.zones.map((z) => <tr key={z.zoneId}><td>{z.name}</td><td><LevelTag level={z.level} /></td><td className="num">{z.density.toFixed(1)}/m²</td><td>{z.reasons.join(" ")}</td></tr>)}</tbody></table>
          <p className="dim">The worst of three runs with {n(check.people)} people.</p>
          <p className="dim">Zones on the way in can crowd too. Simulated people who stand still do not step aside, so crowding where walkers meet them may be overstated.</p></>}
        <p className="dim">These are estimates. They assume people arrive as you described and each lane keeps its speed. Time a real lane for 10 minutes before you rely on them.</p>
      </>}
    </div>
  );
}
