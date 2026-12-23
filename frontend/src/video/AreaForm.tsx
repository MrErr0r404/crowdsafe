import { can } from "../components/ui";
import { useStore } from "../store";
import type { Zone } from "../types";
import type { Draft, Pt } from "./model";

interface Props { zones: Zone[]; areas: Draft[]; setAreas: (a: Draft[]) => void; marking: Pt[] | null; setMarking: (m: Pt[] | null) => void; sending: boolean; run: () => void }

/** Names the marked areas, takes their real size and starts the count. */
export default function AreaForm({ zones, areas, setAreas, marking, setMarking, sending, run }: Props) {
  const allowed = can(useStore((s) => s.user)?.role, "operator");
  const ready = areas.length > 0 && areas.every((a) => a.zoneId && Number(a.a) >= 1 && Number(a.b) >= 1);
  return <>
    <h2>Mark the floor to watch</h2>
    <p>{marking ? `Click corner ${marking.length + 1} of 4, going around a rectangle on the floor.` : "Mark a rectangle of floor, such as a doorway, corridor or queue. Then enter its real size: side A is the first side you drew, side B the second."}</p>
    {areas.map((a, i) => {
      const edit = (p: Partial<Draft>) => setAreas(areas.map((x, k) => (k === i ? { ...x, ...p } : x)));
      return <div className="row" key={i}><label>Zone <select value={a.zoneId} onChange={(e) => edit({ zoneId: e.target.value })}>{zones.map((z) => <option key={z.id} value={z.id} disabled={areas.some((x, k) => k !== i && x.zoneId === z.id)}>{z.name}</option>)}</select></label>
        <label>Side A (m)<input type="number" min={1} max={200} step={0.1} value={a.a} onChange={(e) => edit({ a: e.target.value })} /></label><label>Side B (m)<input type="number" min={1} max={200} step={0.1} value={a.b} onChange={(e) => edit({ b: e.target.value })} /></label>
        <button onClick={() => setAreas(areas.filter((_, k) => k !== i))}>Remove</button></div>;
    })}
    <div className="buttons"><button disabled={sending || areas.length >= Math.min(zones.length, 8)} onClick={() => setMarking(marking ? null : [])}>{marking ? "Cancel marking" : areas.length ? "Mark another area" : "Mark an area"}</button>
      <button className="primary" disabled={!ready || sending || !!marking || !allowed} onClick={run}>{sending ? "Sending the video" : "Count people"}</button></div>
  </>;
}
