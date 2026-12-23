import { useState } from "react";
import type { Entrance, Exit, Obstacle, Zone } from "../types";
import { area, dist, type P } from "./geometry";
import type { Kind } from "./shapes";

/** The numbers and settings of the selected shape. */
export default function Properties({ kind, o, edit, off, removeCorner }: { kind: Kind; o: any; edit: (p: object) => void; off: boolean; removeCorner?: () => void }) {
  const num: NumberField = (k, label, p = {}) => <label>{label}<input type="number" disabled={off} value={o[k]} step="any" {...p} onChange={(e) => e.target.value !== "" && edit({ [k]: Number(e.target.value) })} /></label>;
  const e = o as Exit, z = o as Zone, b = o as Obstacle, g = o as Entrance;
  return (
    <section className="props"><h2>Properties</h2>
      <label>Name<input disabled={off} value={o.name} maxLength={80} onChange={(ev) => edit({ name: ev.target.value })} /></label>
      {kind === "zones" && <>
        <label>Type<select disabled={off} value={z.type} onChange={(ev) => edit({ type: ev.target.value, stepFree: ev.target.value !== "stairs" && z.stepFree })}>{["walkable", "corridor", "stairs", "assembly", "assistance", "stage", "restricted"].map((t) => <option key={t}>{t}</option>)}</select></label>
        <p className="dim">{Math.round(area(z.polygonM as P[]))} m²</p>
        {num("capacity", "Capacity, people", { min: 0 })}
        <label>Usual use<select disabled={off} value={z.densityProfile} onChange={(ev) => edit({ densityProfile: ev.target.value })}><option value="moving">People walking</option><option value="standing">People standing</option></select></label>
        {num("slopePct", "Slope, %", { min: 0, max: 30 })}
        <label className="check"><input type="checkbox" disabled={off} checked={z.stepFree} onChange={(ev) => edit({ stepFree: ev.target.checked })} /> Step-free</label></>}
      {kind === "exits" && <ExitFields e={e} edit={edit} off={off} num={num} />}
      {kind === "entrances" && <>{num("ratePerMin", "Entry rate, people/min", { min: 0, max: 5000 })}<p className="dim">{dist(...(g.segmentM as [P, P])).toFixed(1)} m wide</p></>}
      {kind === "obstacles" && b.polygonM.length === 2 && num("thicknessM", "Thickness, m", { min: 0, max: 5 })}
      {removeCorner && <button disabled={off} onClick={removeCorner}>Remove last corner</button>}
    </section>
  );
}

type NumberField = (key: string, label: string, limits?: object) => React.JSX.Element;
function ExitFields({ e, edit, off, num }: { e: Exit; edit: (p: object) => void; off: boolean; num: NumberField }) {
  const [override, setOverride] = useState<{ v: string | number; r: string }>({ v: e.capacityOverridePerMin ?? "", r: e.overrideReason });
  return <>
    {num("widthM", "Clear width, m", { min: 0 })}
    {num("flowRatePerMPerMin", "Flow rate, people/m/min", { min: 1, max: e.stepFree ? 82 : 66 })}
    {num("conditionFactor", "Condition factor, 0 to 1", { min: 0, max: 1, step: 0.05 })}
    <p>Capacity <strong className="num">{Math.round(e.capacityOverridePerMin ?? e.widthM * e.flowRatePerMPerMin * e.conditionFactor)}/min</strong>{e.capacityOverridePerMin !== null && " (override)"}</p>
    <label>Status<select disabled={off} value={e.status} onChange={(ev) => edit({ status: ev.target.value })}>{["open", "restricted", "blocked", "reserve"].map((t) => <option key={t}>{t}</option>)}</select></label>
    <label className="check"><input type="checkbox" disabled={off} checked={e.stepFree} onChange={(ev) => edit({ stepFree: ev.target.checked, flowRatePerMPerMin: ev.target.checked ? 60 : 48 })} /> Step-free</label>
    <details><summary>Override the capacity</summary><form onSubmit={(ev) => { ev.preventDefault(); edit(override.v === "" ? { capacityOverridePerMin: null, overrideReason: "" } : { capacityOverridePerMin: Number(override.v), overrideReason: override.r }); }}>
      <label>People per minute<input type="number" min={0} value={override.v} disabled={off} onChange={(ev) => setOverride({ ...override, v: ev.target.value })} /></label>
      <label>Reason<input value={override.r} disabled={off} required={override.v !== ""} onChange={(ev) => setOverride({ ...override, r: ev.target.value })} /></label><button disabled={off}>{override.v === "" ? "Use computed capacity" : "Apply override"}</button></form></details>
  </>;
}
