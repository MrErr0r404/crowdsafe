import { useEffect, useState } from "react";
import { post } from "../api";
import { can, Dialog } from "../components/ui";
import { useStore } from "../store";
import type { EvacuationPlan, Venue } from "../types";
import { duration, planWith, type LiveState } from "./model";

const pct = (x: number) => `${Math.round(x * 100)}%`;

export default function Decision({ live, venue }: { live: LiveState; venue: Venue }) {
  const { user, runId, say, set } = useStore();
  const [mode, setMode] = useState<"reject" | "modify" | null>(null);
  const [busy, setBusy] = useState(false);
  const plan = planWith(live, "proposed") ?? planWith(live, "proposed", "inflow");
  const active = planWith(live, "active"), inflow = planWith(live, "active", "inflow");
  useEffect(() => setMode(null), [plan?.id]);
  const name = (id: string) => [...venue.zones, ...venue.exits].find((x) => x.id === id)?.name.replace(/\s*\(.*/, "") ?? id;
  const operator = can(user?.role, "operator");
  const decide = async (decision: string, reason = "", assignments?: unknown) => {
    if (!plan) return;
    setBusy(true);
    try {
      await post(`/runs/${runId}/plans/${plan.id}/decision`, { decision, version: plan.version, reason, assignments }, true);
      say(decision === "reject" ? "Plan rejected." : "Plan approved and active.");
      setMode(null);
    } catch (e: any) { say(e.message, true); } finally { setBusy(false); }
  };
  const ask = (phased: boolean) => post(`/runs/${runId}/plans`, { phased }).catch((e) => say(e.message, true));

  if (!plan) return (
    <section className="decision quietly">
      <h2>{active ? "Active plan" : "No plan waiting"}</h2>
      {active ? <>
        <p>{active.action}</p>
        <p className="dim">Approved by {active.decidedBy}. Checked again every 15 s of run time.</p>
        <Countdown live={live} name={name} />
      </> : live.run?.strategy === "baseline" ? <p className="dim">This run shows what people do without guidance.</p>
        : <p className="dim">A recommendation appears here when it would help by at least 5% or remove a danger.</p>}
      {inflow && <p>Entry: {inflow.action}</p>}
      {operator && live.run?.strategy !== "baseline" && live.status !== "completed" && live.status !== "created" &&
        <div className="buttons"><button onClick={() => ask(false)}>Ask for a plan</button><button onClick={() => ask(true)}>Ask for a phased plan</button></div>}
    </section>
  );

  const full = plan.scope === "full", allowed = operator && (!full || can(user?.role, "supervisor"));
  const left = Math.max(0, Math.round((plan.expiresMs - live.simTimeMs) / 1000));
  return (
    <section className="decision" aria-live="polite" data-testid="decision">
      <h2>{plan.kind === "inflow" ? "Entry control" : full ? "Full evacuation" : "Recommended plan"} <span className="dim">{plan.urgency} urgency, expires in {left} s</span></h2>
      {!plan.valid && <div className="problem" role="alert"><strong>This is the least harmful option found, not a safe plan.</strong><ul>{plan.violations.map((v) => <li key={v}>{v}</li>)}</ul></div>}
      <p className="action">{plan.action}</p>
      {plan.kind === "evacuation" && <p className="effect"><span>Estimated clearance</span> <strong className="num">{duration(plan.etaSec)}</strong> <span>instead of {duration(plan.noActionEtaSec)}</span></p>}
      <details open={plan.diff.length > 0 && plan.diff.length <= 6}>
        <summary>What changes ({plan.diff.length})</summary>
        <table><tbody>{plan.diff.map((d) => <tr key={d.zoneId + d.exitId}><td>{name(d.zoneId)} to {name(d.exitId)}</td><td className="num">{pct(d.fromShare)} → {pct(d.toShare)}</td><td className="dim">{d.why}</td></tr>)}</tbody></table>
      </details>
      <details>
        <summary>Why, and how sure ({plan.confidenceLabel} confidence)</summary>
        <p>{plan.rationale}</p>
        {plan.riskOfInaction && <p>If nothing changes: {plan.riskOfInaction}</p>}
        <p>{plan.expectedEffect}</p>
        <ul>{plan.limitations.map((l) => <li key={l}>{l}</li>)}</ul>
        {plan.exitLoads.length > 0 && <table><tbody>{plan.exitLoads.map((l) => <tr key={l.exitId}><td>{name(l.exitId)}</td><td className="num">{l.people} people</td><td className="num">clear in {duration(l.finishSec)}</td></tr>)}</tbody></table>}
      </details>
      <div className="buttons">
        <button className="primary" disabled={!allowed || busy} onClick={() => decide("approve")}>Approve</button>
        {plan.kind === "evacuation" && <button disabled={!operator || busy} onClick={() => set({ screen: "sandbox" })}>Test first</button>}
        {plan.kind === "evacuation" && <button disabled={!allowed || busy} onClick={() => setMode("modify")}>Modify</button>}
        <button disabled={!operator || busy} onClick={() => setMode("reject")}>Reject</button>
      </div>
      {operator && !allowed && <p className="dim">A supervisor has to approve a full evacuation.</p>}
      {mode === "reject" && <Reject onClose={() => setMode(null)} onSend={(r) => decide("reject", r)} />}
      {mode === "modify" && <Modify plan={plan} venue={venue} live={live} name={name} onClose={() => setMode(null)} onSend={(r, a) => decide("modify", r, a)} />}
    </section>
  );
}

function Countdown({ live, name }: { live: LiveState; name: (id: string) => string }) {
  const rows = Object.entries(live.analytics?.release ?? {});
  if (!rows.length) return null;
  return <table><caption>Phased release</caption><tbody>{rows.sort((a, b) => a[1] - b[1]).map(([z, s]) => <tr key={z}><td>{name(z)}</td><td className="num">{s > 0 ? `release in ${s} s` : "released"}</td></tr>)}</tbody></table>;
}

function Reject({ onClose, onSend }: { onClose: () => void; onSend: (r: string) => void }) {
  const [reason, setReason] = useState("");
  return (
    <Dialog title="Reject this plan" onClose={onClose}>
      <form onSubmit={(e) => { e.preventDefault(); onSend(reason); }}>
        <label>Reason, for the audit log<input autoFocus required maxLength={500} value={reason} onChange={(e) => setReason(e.target.value)} /></label>
        <footer><button type="button" onClick={onClose}>Back</button><button className="primary">Reject plan</button></footer>
      </form>
    </Dialog>
  );
}

function Modify({ plan, venue, live, name, onClose, onSend }: { plan: EvacuationPlan; venue: Venue; live: LiveState; name: (id: string) => string; onClose: () => void; onSend: (r: string, a: unknown) => void }) {
  const exits = venue.exits.filter((e) => ["open", "restricted"].includes(live.analytics!.state.exits.find((x) => x.exitId === e.id)!.status));
  const zones = [...new Set(plan.assignments.map((a) => a.zoneId))];
  const [v, setV] = useState<Record<string, number>>(Object.fromEntries(plan.assignments.map((a) => [`${a.zoneId}|${a.exitId}`, Math.round(a.share * 100)])));
  const [reason, setReason] = useState("");
  const total = (z: string) => exits.reduce((s, e) => s + (v[`${z}|${e.id}`] || 0), 0);
  const ok = zones.every((z) => total(z) === 100);
  return (
    <Dialog title="Change the plan" onClose={onClose}>
      <form onSubmit={(e) => {
        e.preventDefault();
        if (ok) onSend(reason, zones.flatMap((z) => exits.map((x) => ({ zoneId: z, exitId: x.id, share: (v[`${z}|${x.id}`] || 0) / 100 }))).filter((a) => a.share > 0));
      }}>
        <table className="shares"><thead><tr><th>Zone</th>{exits.map((e) => <th key={e.id}>{name(e.id)}</th>)}<th>Total</th></tr></thead>
          <tbody>{zones.map((z) => <tr key={z}><td>{name(z)}</td>{exits.map((e) => <td key={e.id}><input type="number" min={0} max={100} step={5} aria-label={`${name(z)} to ${name(e.id)}, percent`}
            value={v[`${z}|${e.id}`] ?? 0} onChange={(ev) => setV({ ...v, [`${z}|${e.id}`]: Number(ev.target.value) })} /></td>)}<td className={total(z) === 100 ? "num" : "num warn"}>{total(z)}%</td></tr>)}</tbody></table>
        {!ok && <p className="warn">Each zone must total 100%.</p>}
        <label>Reason, for the audit log<input required maxLength={500} value={reason} onChange={(e) => setReason(e.target.value)} /></label>
        <footer><button type="button" onClick={onClose}>Back</button><button className="primary" disabled={!ok}>Approve changed plan</button></footer>
      </form>
    </Dialog>
  );
}
