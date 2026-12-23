import { useState } from "react";
import { post } from "../api";
import { useStore } from "../store";
import type { Venue } from "../types";
import type { LiveState } from "./model";

/** Counts typed in by a person. Only the zones that were filled in are sent. */
export default function CountForm({ live, venue, off }: { live: LiveState; venue: Venue; off: boolean }) {
  const { runId, say } = useStore();
  const [v, setV] = useState<Record<string, { count?: string; densest?: string }>>({});
  const [busy, setBusy] = useState(false);
  const filled = Object.entries(v).filter(([, x]) => x.count);
  const send = async () => {
    setBusy(true);
    try {
      await post(`/runs/${runId}/counts`, { counts: filled.map(([zoneId, x]) => ({ zoneId, count: Number(x.count), densest: x.densest ? Number(x.densest) : null })) });
      setV({});
      say("Counts saved.");
    } catch (e: any) { say(e.details?.[0]?.problem ?? e.message, true); } finally { setBusy(false); }
  };
  return (
    <form className="counts" onSubmit={(e) => { e.preventDefault(); send(); }}>
      {live.analytics!.state.zones.map((z) => {
        const name = venue.zones.find((x) => x.id === z.zoneId)?.name ?? z.zoneId, x = v[z.zoneId] ?? {};
        const change = (p: object) => setV({ ...v, [z.zoneId]: { ...x, ...p } });
        return (
          <fieldset key={z.zoneId} disabled={off || busy}><legend>{name}</legend>
            <label>People<input type="number" min={0} max={100000} required={!!x.densest} aria-label={`${name}, people`} value={x.count ?? ""} onChange={(e) => change({ count: e.target.value })} /></label>
            <label>Densest /m²<input type="number" min={0} max={12} step={0.1} aria-label={`${name}, densest spot in people per square metre`} value={x.densest ?? ""} onChange={(e) => change({ densest: e.target.value })} /></label>
            <p className="dim">{z.notMeasured.includes("count") ? "Not counted yet" : `${z.count} counted ${Math.round(z.dataAgeSec)} s ago`}</p>
          </fieldset>);
      })}
      <button className="primary" disabled={off || busy || !filled.length}>Save counts</button>
      <p className="dim">Count again within 2 minutes, or the zone turns unknown. "Densest" is the tightest spot you can see. Without it a local crush can stay hidden.</p>
    </form>
  );
}
