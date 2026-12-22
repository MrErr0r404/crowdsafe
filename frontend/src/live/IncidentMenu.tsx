import { useEffect, useRef, useState } from "react";
import { post, put } from "../api";
import type { P } from "../components/MapCanvas";
import { can, Dialog } from "../components/ui";
import { useStore } from "../store";
import type { ExitState, Incident, Venue } from "../types";

export interface Placing { hint: string; place: (p: P) => void }
interface Props { venue: Venue; exits: ExitState[]; phase: string; disabled: boolean; placing: Placing | null; setPlacing: (p: Placing | null) => void }

/** Every incident takes three clicks or fewer: open the menu, choose the type, choose the place. */
export default function IncidentMenu({ venue, exits, phase, disabled, setPlacing }: Props) {
  const { runId, say, user } = useStore();
  const [open, setOpen] = useState(false);
  const [pick, setPick] = useState<"exit_blocked" | "exit_restricted" | "barrier_failure" | null>(null);
  const [confirm, setConfirm] = useState(false);
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    const off = (e: Event) => { if (e instanceof KeyboardEvent ? e.key === "Escape" : !box.current?.contains(e.target as Node)) { setOpen(false); setPick(null); } };
    addEventListener("pointerdown", off);
    addEventListener("keydown", off);
    return () => { removeEventListener("pointerdown", off); removeEventListener("keydown", off); };
  }, [open]);
  const close = () => { setOpen(false); setPick(null); };
  const send = (type: string, targetId = "", params: Record<string, unknown> = {}) => {
    close();
    setPlacing(null);
    post<Incident>(`/runs/${runId}/incidents`, { type, targetId, params }, true).then(() => say("Incident reported.")).catch((e) => say(e.message, true));
  };
  const atPoint = (hint: string, type: string, params: Record<string, unknown>) => {
    close();
    setPlacing({ hint, place: ([x, y]) => send(type, "", { x: Math.round(x * 10) / 10, y: Math.round(y * 10) / 10, ...params }) });
  };
  const corridor = () => {
    close();
    let first: P | null = null;
    const place = (p: P) => {
      if (!first) { first = p; setPlacing({ hint: "Click where the responder route ends.", place }); return; }
      setPlacing(null);
      put(`/runs/${runId}/corridor`, { pointsM: [first, p] }).then(() => say("Responder route reserved.")).catch((e) => say(e.message, true));
    };
    setPlacing({ hint: "Click where the responder route starts.", place });
  };
  const usable = (id: string) => ["open", "restricted"].includes(exits.find((e) => e.exitId === id)?.status ?? "open");
  const targets = pick === "barrier_failure" ? venue.obstacles.filter((o) => o.kind !== "obstacle") : venue.exits.filter((e) => usable(e.id));
  return (
    <div className="menu" ref={box}>
      <button className="primary" aria-expanded={open} disabled={disabled} onClick={() => { setOpen(!open); setPick(null); }}>Report incident</button>
      {open && (
        <div className="sheet">
          {pick ? <>
            <p>{pick === "barrier_failure" ? "Which barrier failed?" : "Which exit?"}</p>
            {targets.map((t) => <button key={t.id} onClick={() => send(pick, t.id, pick === "exit_restricted" ? { factor: 0.5 } : {})}>{t.name || t.id}</button>)}
            {targets.length === 0 && <p className="dim">Nothing to choose here.</p>}
          </> : <>
            <button onClick={() => setPick("exit_blocked")}>Exit blocked</button>
            <button onClick={() => setPick("exit_restricted")}>Exit partly blocked (half capacity)</button>
            <button onClick={() => atPoint("Click the place of the fire or smoke.", "fire", { radiusM: 4, growthMPerS: 0.05 })}>Fire or smoke</button>
            <button onClick={() => atPoint("Click the place of the medical emergency.", "medical", { radiusM: 3 })}>Medical emergency</button>
            <button onClick={() => setPick("barrier_failure")}>Barrier failure</button>
            <button onClick={() => send("stage_surge", "stage", { share: 0.5, radiusM: 40, durationSec: 60 })}>Surge towards the stage</button>
            <button onClick={() => send("severe_weather", "", { surfaceFactor: 0.75 })}>Severe weather</button>
            <hr />
            <button onClick={corridor}>Reserve a responder route</button>
            <button onClick={() => { close(); put(`/runs/${runId}/corridor`, { pointsM: [] }).then(() => say("Responder route removed.")).catch((e) => say(e.message, true)); }}>Remove the responder route</button>
            {phase === "event" && <button disabled={!can(user?.role, "supervisor")} onClick={() => { close(); setConfirm(true); }}>Start a full evacuation{can(user?.role, "supervisor") ? "" : " (supervisor only)"}</button>}
          </>}
        </div>)}
      {confirm && <Dialog title="Start a full evacuation?" onClose={() => setConfirm(false)}>
        <p>Everyone inside begins to leave. CrowdSafe then proposes exit guidance for your approval. This cannot be undone in this run.</p>
        <footer><button onClick={() => setConfirm(false)}>Keep the event running</button><button className="primary" onClick={() => { setConfirm(false); send("egress_start"); }}>Start the evacuation</button></footer>
      </Dialog>}
    </div>
  );
}
