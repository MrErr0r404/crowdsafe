import { useState } from "react";
import { get, post } from "../api";
import { can, Empty, Failed, Loading, useLoad } from "../components/ui";
import { duration } from "../live/model";
import { useStore } from "../store";
import type { Venue } from "../types";

interface Result {
  result: string; people: number; targetSec: number; capacityPerMin: number; idealClearanceSec: number | null; guidedClearanceSec: number | null; unguidedClearanceSec: number | null;
  exitRemoval: { exitId: string; name: string; clearanceSec: number | null; extraSec: number | null; result: string }[];
  routes: { zoneId: string; exitId: string; share: number; narrowestM: number; at: string }[];
  findings: { result: string; title: string; detail: string; fix: string }[];
}
const WORD: Record<string, string> = { pass: "Pass", warning: "Warning", fail: "Fail" };
const MARK: Record<string, string> = { pass: "●", warning: "▲", fail: "◆" };
const Verdict = ({ r }: { r: string }) => <span className={`verdict ${r}`}>{MARK[r]} {WORD[r]}</span>;

export default function Audit() {
  const { venueId, set, user, say } = useStore();
  const venues = useLoad(() => get<{ id: string; name: string }[]>("/venues"), []);
  const venue = useLoad(() => get<Venue>(`/venues/${venueId}`), [venueId]);
  const [people, setPeople] = useState(5000);
  const [target, setTarget] = useState(8);
  const [r, setR] = useState<Result | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const run = async () => {
    setBusy(true);
    setError("");
    try { setR(await post<Result>(`/venues/${venueId}/audit`, { people, targetSec: target * 60 })); } catch (e: any) { setError(e.message); setR(null); } finally { setBusy(false); }
  };
  const name = (id: string) => [...(venue.data?.zones ?? []), ...(venue.data?.exits ?? [])].find((x) => x.id === id)?.name ?? id;
  const worst = Math.max(...(r?.exitRemoval.map((x) => x.clearanceSec ?? 0) ?? [0]), r?.targetSec ?? 0);
  return (
    <div className="page">
      <h1>Safety audit</h1>
      <form className="row" onSubmit={(e) => { e.preventDefault(); run(); }}>
        <label>Venue <select value={venueId} onChange={(e) => { set({ venueId: e.target.value }); setR(null); }}>{venues.data?.map((v) => <option key={v.id} value={v.id}>{v.name}</option>)}</select></label>
        <label>People <input type="number" min={1} max={200000} required value={people} onChange={(e) => setPeople(Number(e.target.value))} /></label>
        <label>Target clearance, minutes <input type="number" min={1} max={120} step={0.5} required value={target} onChange={(e) => setTarget(Number(e.target.value))} /></label>
        <button className="primary" disabled={busy}>{busy ? "Checking" : "Run audit"}</button>
      </form>
      {venue.data && <p>{venue.data.fallbackPlan ? `Fallback plan approved by ${venue.data.fallbackPlan.approvedBy} on ${new Date(venue.data.fallbackPlan.approvedAt).toLocaleDateString()}.` : "This venue has no approved fallback plan."}{" "}
        <button disabled={!can(user?.role, "supervisor")} title="Needs a supervisor" onClick={() => post(`/venues/${venueId}/fallback`).then(() => { say("Fallback plan approved."); venue.reload(); }).catch((e) => say(e.message, true))}>{venue.data.fallbackPlan ? "Recompute and approve again" : "Compute and approve one"}</button></p>}
      {error && <Failed error={error} retry={run} />}
      {busy && <Loading what="Testing each exit" />}
      {!r && !busy && !error && <Empty title="No audit yet.">Run the audit to check exit capacity and find the exit this venue can least afford to lose.</Empty>}
      {r && !busy && <>
        <dl className="strip big">
          <div><dt>Result</dt><dd><Verdict r={r.result} /></dd></div><div><dt>Exit capacity</dt><dd className="num">{Math.round(r.capacityPerMin)}<small> people/min</small></dd></div>
          <div><dt>Best possible</dt><dd className="num">{duration(r.idealClearanceSec)}</dd></div><div><dt>With guidance</dt><dd className="num">{duration(r.guidedClearanceSec)}</dd></div><div><dt>Without guidance</dt><dd className="num">{duration(r.unguidedClearanceSec)}</dd></div>
        </dl>
        <h2>If one exit fails</h2>
        <table className="removal"><thead><tr><th>Exit lost</th><th>Clearance, target {duration(r.targetSec)}</th><th>Extra time</th><th>Result</th></tr></thead><tbody>{r.exitRemoval.map((x) => (
          <tr key={x.exitId}><td>{x.name}</td><td><div className="barwrap"><i className={x.result} style={{ width: `${x.clearanceSec === null ? 100 : (x.clearanceSec / worst) * 100}%` }} /><b style={{ left: `${(r.targetSec / worst) * 100}%` }} /><span className="num">{x.clearanceSec === null ? "Some people cannot leave" : duration(x.clearanceSec)}</span></div></td>
            <td className="num">{x.extraSec === null ? "" : `+${duration(x.extraSec)}`}</td><td><Verdict r={x.result} /></td></tr>))}</tbody></table>
        <h2>Findings</h2>
        <table><thead><tr><th>Result</th><th>Check</th><th>Detail</th><th>Suggested fix</th></tr></thead><tbody>{r.findings.map((f, i) => <tr key={i}><td><Verdict r={f.result} /></td><td>{f.title}</td><td>{f.detail}</td><td>{f.fix}</td></tr>)}</tbody></table>
        <details><summary>Narrowest point on each route</summary><table><thead><tr><th>Route</th><th>Share</th><th>Narrowest</th><th>Where</th></tr></thead><tbody>{r.routes.map((x, i) => <tr key={i}><td>{name(x.zoneId)} to {name(x.exitId)}</td><td className="num">{Math.round(x.share * 100)}%</td><td className="num">{x.narrowestM} m</td><td>{x.at}</td></tr>)}</tbody></table></details>
        <p className="dim">These are queue-model estimates, not simulation results.</p>
      </>}
    </div>
  );
}
