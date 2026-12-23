import { useState } from "react";
import { get, put } from "../api";
import { can, Failed, LEVEL_TEXT, LevelTag, Loading, useLoad, type Level } from "../components/ui";
import { useStore } from "../store";
import type { LevelBands, Thresholds, Venue } from "../types";

type Use = "moving" | "standing";
interface Doc { current: Thresholds; defaults: Thresholds; history: { version: number; user: string; reason: string; createdAt: string }[] }

export default function Settings() {
  const { palette, set, notice } = useStore();
  const t = useLoad(() => get<Doc>("/settings/thresholds"), []);
  return (
    <div className="page"><h1>Settings</h1>
      <h2>Risk colours</h2>
      <div className="seg" role="group" aria-label="Palette"><button aria-pressed={palette === "standard"} onClick={() => set({ palette: "standard" })}>Standard</button><button aria-pressed={palette === "safe"} onClick={() => set({ palette: "safe" })}>Colour-blind safe</button></div>
      <p className="row">{(["green", "yellow", "red", "critical", "unknown"] as Level[]).map((l) => <LevelTag key={l} level={l} />)}</p>
      <h2>Density thresholds (people/m²)</h2>
      {t.error ? <Failed error={t.error} retry={t.reload} /> : !t.data ? <Loading /> : <Form key={t.data.current.version} doc={t.data} reload={t.reload} />}
      <h2>About</h2><p>{notice}</p>
    </div>
  );
}

function Form({ doc, reload }: { doc: Doc; reload: () => void }) {
  const { user, say, venueId } = useStore();
  const venue = useLoad(() => get<Venue>(`/venues/${venueId}`), [venueId]);
  const [v, setV] = useState(doc.current);
  const [reason, setReason] = useState("");
  const [zone, setZone] = useState("");
  const off = !can(user?.role, "supervisor");
  const save = () => put("/settings/thresholds", { moving: v.moving, standing: v.standing, zoneOverrides: v.zoneOverrides, reason }).then(() => { say("Thresholds saved. New runs use them."); reload(); }).catch((e) => say(e.details?.[0]?.problem ?? e.message, true));
  const row = (label: string, b: LevelBands, change: (b: LevelBands) => void, extra?: React.ReactNode) => (
    <tr key={label}><td>{label}</td>{(["yellow", "red", "critical"] as const).map((k) => <td key={k}><input type="number" step={0.1} min={0.1} max={10} disabled={off} aria-label={`${label}, ${LEVEL_TEXT[k]} from`} value={b[k]} onChange={(e) => change({ ...b, [k]: Number(e.target.value) })} /></td>)}<td>{extra}</td></tr>);
  const names = Object.fromEntries((venue.data?.zones ?? []).map((z) => [`${venueId}/${z.id}`, z.name]));
  const overrides = Object.entries(v.zoneOverrides) as [string, Partial<Record<Use, LevelBands>>][];
  return (
    <form onSubmit={(e) => { e.preventDefault(); save(); }}>
      <p className="dim">Version {doc.current.version}. These are engineering defaults, not certified limits. A qualified crowd-safety professional must review them before real use.{off && " Changing them needs a supervisor."}</p>
      <table><thead><tr><th>Use</th><th>Watch from</th><th>High risk from</th><th>Critical from</th><th /></tr></thead><tbody>
        {row("People walking", v.moving, (b) => setV({ ...v, moving: b }))}{row("People standing", v.standing, (b) => setV({ ...v, standing: b }))}
        {overrides.flatMap(([id, o]) => (Object.keys(o) as Use[]).map((u) => row(`${names[id] ?? id}, ${u}`, o[u]!, (b) => setV({ ...v, zoneOverrides: { ...v.zoneOverrides, [id]: { ...o, [u]: b } } as any }),
          <button type="button" disabled={off} onClick={() => { const left: any = { ...o }; delete left[u]; const all: any = { ...v.zoneOverrides, [id]: left }; if (!Object.keys(left).length) delete all[id]; setV({ ...v, zoneOverrides: all }); }}>Remove</button>)))}
      </tbody></table>
      <div className="row"><label>Zone with its own thresholds <select value={zone} disabled={off} onChange={(e) => setZone(e.target.value)}><option value="">Choose</option>{venue.data?.zones.filter((z) => z.type !== "stage" && z.type !== "restricted").map((z) => <option key={z.id} value={z.id}>{z.name}</option>)}</select></label>
        <button type="button" disabled={off || !zone} onClick={() => setV({ ...v, zoneOverrides: { ...v.zoneOverrides, [`${venueId}/${zone}`]: { moving: v.moving, standing: v.standing } } as any })}>Add zone</button></div>
      <label>Reason for the change<input required minLength={5} maxLength={500} disabled={off} value={reason} onChange={(e) => setReason(e.target.value)} /></label>
      <div className="buttons"><button className="primary" disabled={off}>Save thresholds</button><button type="button" disabled={off} onClick={() => setV({ ...doc.defaults, version: v.version })}>Load the defaults</button></div>
      {doc.history.length > 0 && <details><summary>Change history</summary><ul className="plain">{doc.history.map((h) => <li key={h.version}><span>Version {h.version} by {h.user}: {h.reason}</span><span className="dim">{new Date(h.createdAt).toLocaleString()}</span></li>)}</ul></details>}
    </form>
  );
}
