import { LEVEL_TEXT, LevelIcon, type Level } from "../components/ui";
import { useStore, type Layers } from "../store";
import type { Venue } from "../types";
import { causeText, duration, HORIZONS, outlook, perM2, type LiveState } from "./model";

/** What each zone is heading for, the most urgent first. */
export function OutlookList({ live, venue }: { live: LiveState; venue: Venue }) {
  const set = useStore((s) => s.set);
  return <>
    <p className="dim">Predicted density in people/m². Levels here come from density alone.</p>
    <ul className="alerts">{outlook(live).map((o) => (
      <li key={o.zoneId}>
        <button className="link" onClick={() => set({ zone: o.zoneId })}>{venue.zones.find((z) => z.id === o.zoneId)?.name}</button>
        {o.steps.length ? <dl className="steps">{o.steps.map((s) => (
          <div key={s.sec}><dt>{s.sec ? `${s.sec} s` : "Now"}</dt><dd className="num"><LevelIcon level={s.level} size={11} /> {perM2(s.density)}<span className="sr"> {LEVEL_TEXT[s.level]}</span></dd></div>))}</dl>
          : <p>Unknown. There is no recent data to forecast from.</p>}
        {o.steps.length > 0 && <p className="dim">{o.timeToRed === null ? "High risk not expected within 2 min" : o.timeToRed === 0 ? "At high-risk density now" : `High risk in about ${duration(o.timeToRed)}`}{o.cause && `. ${causeText(o.cause)}`}. Confidence {Math.round(o.confidence * 100)}%.</p>}
      </li>))}</ul></>;
}

/** Choose the moment the map shows, and read what the colours mean. */
export function MapView({ live, layers, positions }: { live: LiveState; layers: Layers; positions: boolean }) {
  const { horizon, set } = useStore();
  const s = live.analytics!.scale?.moving ?? { yellow: 2, red: 4, critical: 5 };
  const still = live.analytics!.scale?.standing;
  const band: [Level, string][] = [["green", `under ${s.yellow}`], ["yellow", `from ${s.yellow}`], ["red", `from ${s.red}`], ["critical", `from ${s.critical}`], ["unknown", "no data"]];
  return (
    <div className="viewbar">
      <div className="seg" role="group" aria-label="Moment shown on the map">{HORIZONS.map((h) => <button key={h} className="small" aria-pressed={horizon === h} onClick={() => set({ horizon: h })}>{h ? `+${h} s` : "Now"}</button>)}</div>
      <ul className="legend" aria-label="People per square metre">{band.map(([l, text]) => <li key={l}><LevelIcon level={l} size={11} /> {LEVEL_TEXT[l]} <span className="dim">{text}</span></li>)}<li className="dim">people/m² when walking{still && `; standing crowds: ${still.yellow}, ${still.red}, ${still.critical}`}{positions && layers.heat && !horizon && ". Heatmap from Watch up"}</li></ul>
    </div>
  );
}
