import { useEffect, useState } from "react";
import { get, post } from "../api";
import { Empty, Failed, useLoad } from "../components/ui";
import { useStore } from "../store";
import type { EntryPlan, Venue } from "../types";
import { openZones } from "../zones";
import { minutesBetween, percents, problemWith, shares } from "./model";
import PlanResult, { type Result } from "./PlanResult";

interface GateForm { id: string; name: string; lanes: number; share: number; space: number }
const PATTERNS: [string, number[]][] = [["Evenly", [25, 25, 25, 25]], ["Late rush", [12.5, 12.5, 37.5, 37.5]], ["Early rush", [37.5, 37.5, 12.5, 12.5]]];
export default function EntryPlanner() {
  const { venueId, set } = useStore();
  const venues = useLoad(() => get<{ id: string; name: string }[]>("/venues"), []);
  const venue = useLoad(() => get<Venue>(`/venues/${venueId}`), [venueId]);
  const [f, setF] = useState({ people: 3000, opens: "17:00", starts: "18:00", lanePerMin: 10, maxWaitMin: 10 });
  const [quarters, setQuarters] = useState(PATTERNS[1][1]);
  const [gates, setGates] = useState<GateForm[]>([]);
  const [zones, setZones] = useState<{ id: string; name: string; share: number }[]>([]);
  const [r, setR] = useState<{ id: number; plan: EntryPlan; opens: string; result: Result } | null>(null);
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  useEffect(() => {
    const v = venue.data;
    if (!v || v.id !== venueId) return;
    const split = percents(v.entrances.map(() => 1)), open = openZones(v);
    const room = percents(open.map((z) => (z.type === "walkable" ? z.capacity || z.areaM2 : 0)));
    setGates(v.entrances.map((e, i) => ({ id: e.id, name: e.name, lanes: 3, share: split[i], space: 0 })));
    setZones(open.map((z, i) => ({ id: z.id, name: z.name, share: room[i] })));
    setR(null);
    setError("");
  }, [venue.data, venueId]);

  const duration = minutesBetween(f.opens, f.starts);
  const gateShares = shares(gates.map((g) => g.share)), zoneShares = shares(zones.map((z) => z.share)), arrive = shares(quarters);
  const problem = problemWith(duration, arrive, gateShares, gates, zoneShares);
  const calculate = async () => {
    setBusy("plan");
    setError("");
    const plan: EntryPlan = {
      people: f.people, durationMin: duration, profile: arrive!, lanePerMin: f.lanePerMin, maxWaitMin: f.maxWaitMin,
      gates: gates.map((g, i) => ({ entranceId: g.id, lanes: g.lanes, share: gateShares![i], spaceM2: g.space })),
      destinations: zones.map((z, i) => ({ zoneId: z.id, share: zoneShares![i] })).filter((d) => d.share > 0),
    };
    try { setR({ id: Date.now(), plan, opens: f.opens, result: await post<Result>(`/venues/${venueId}/entry-plan`, plan) }); } catch (e: any) { setR(null); setError(e.message); } finally { setBusy(""); }
  };
  const gate = (i: number, p: Partial<GateForm>) => setGates(gates.map((g, k) => (k === i ? { ...g, ...p } : g)));
  if (venues.error || venue.error) return <Failed error={venues.error || venue.error} retry={() => { venues.reload(); venue.reload(); }} />;
  if (venue.data && !venue.data.entrances.length) return <div className="page"><h1>Entry planner</h1><Empty title="This venue has no entrance."><button onClick={() => set({ screen: "editor" })}>Add one in the venue editor</button></Empty></div>;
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
      {r && <PlanResult key={r.id} venueId={venueId} plan={r.plan} opens={r.opens} res={r.result} busy={!!busy} setBusy={setBusy} />}
    </div>
  );
}
