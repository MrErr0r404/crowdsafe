import { useState } from "react";
import { post } from "../api";
import { Dialog } from "../components/ui";
import { useStore } from "../store";
import type { Scenario, Venue } from "../types";

const FIELDS: [keyof Scenario, string, number, number, number, number][] = [
  // key, label, default, min, max, shown as percent
  ["crowdSize", "People", 1000, 100, 20000, 0], ["seed", "Seed", 42, -1e9, 1e9, 0], ["desiredSpeedMean", "Mean walking speed, m/s", 1.34, 0.3, 2, 0], ["reactionMedianSec", "Median reaction delay, s", 15, 0, 120, 0],
  ["reducedMobilityShare", "Reduced mobility, %", 5, 0, 30, 1], ["groupShare", "In groups of 2 to 5, %", 50, 0, 90, 1], ["compliance", "Follow guidance, %", 80, 0, 100, 1], ["urgency", "Urgency, %", 20, 0, 100, 1],
];

export default function ScenarioForm({ venue, onClose, onSaved }: { venue: Venue; onClose: () => void; onSaved: () => void }) {
  const say = useStore((s) => s.say);
  const zones = venue.zones.filter((z) => !["stage", "restricted", "assistance", "stairs"].includes(z.type));
  const total = zones.reduce((s, z) => s + (z.areaM2 || 1), 0);
  const [name, setName] = useState("My scenario");
  const [v, setV] = useState<Record<string, number>>(Object.fromEntries(FIELDS.map((f) => [f[0], f[2]])));
  const [share, setShare] = useState<Record<string, number>>(() => {
    const s = zones.map((z) => Math.floor(((z.areaM2 || 1) / total) * 100));
    if (s.length) s[0] += 100 - s.reduce((a, b) => a + b, 0);
    return Object.fromEntries(zones.map((z, i) => [z.id, s[i]]));
  });
  const [egress, setEgress] = useState(true);
  const [block, setBlock] = useState({ exit: "", at: 30 });
  const sum = Object.values(share).reduce((a, b) => a + b, 0);
  const save = async () => {
    const body: Record<string, unknown> = { venueId: venue.id, name, egressStartSec: egress ? 0 : null, distribution: zones.map((z) => ({ zoneId: z.id, share: share[z.id] / 100 })).filter((d) => d.share > 0), events: block.exit ? [{ timeSec: block.at, type: "exit_blocked", targetId: block.exit, params: {} }] : [] };
    for (const f of FIELDS) body[f[0]] = f[5] ? v[f[0]] / 100 : v[f[0]];
    try { await post("/scenarios", body); say("Scenario saved."); onSaved(); } catch (e: any) { say(e.message, true); }
  };
  return (
    <Dialog title={`New scenario for ${venue.name}`} onClose={onClose}>
      <form onSubmit={(e) => { e.preventDefault(); if (sum === 100) save(); }}>
        <label>Name<input required maxLength={120} value={name} onChange={(e) => setName(e.target.value)} /></label>
        <div className="grid2">{FIELDS.map(([k, l, , min, max]) => <label key={k}>{l}<input type="number" required min={min} max={max} step="any" value={v[k]} onChange={(e) => setV({ ...v, [k]: Number(e.target.value) })} /></label>)}</div>
        <fieldset><legend>Where people start, % <span className={sum === 100 ? "num" : "num warn"}>total {sum}</span></legend><div className="grid2">{zones.map((z) => <label key={z.id}>{z.name}<input type="number" min={0} max={100} value={share[z.id]} onChange={(e) => setShare({ ...share, [z.id]: Number(e.target.value) })} /></label>)}</div></fieldset>
        <label className="check"><input type="checkbox" checked={egress} onChange={(e) => setEgress(e.target.checked)} /> People start leaving at once</label>
        <div className="row"><label>Exit that becomes blocked <select value={block.exit} onChange={(e) => setBlock({ ...block, exit: e.target.value })}><option value="">None</option>{venue.exits.map((e) => <option key={e.id} value={e.id}>{e.name}</option>)}</select></label>
          {block.exit && <label>After, s<input type="number" min={0} max={3600} value={block.at} onChange={(e) => setBlock({ ...block, at: Number(e.target.value) })} /></label>}</div>
        <footer><button type="button" onClick={onClose}>Cancel</button><button className="primary" disabled={sum !== 100}>Save scenario</button></footer>
      </form>
    </Dialog>
  );
}
