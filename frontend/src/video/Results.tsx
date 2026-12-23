import { useState } from "react";
import { CartesianGrid, Legend, Line, LineChart, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { SERIES } from "../components/chart";
import { LEVEL_TEXT, LevelTag } from "../components/ui";
import { clock } from "../live/model";
import { changes, type Doc, type Sample, type ZoneCount } from "./model";

const forecast = (z: ZoneCount) => {
  if (z.level === "unknown") return "The picture is blank or covered";
  return z.timeToRedSec ? `High risk expected in ${Math.round(z.timeToRedSec)} s` : "No warning";
};

/** Counts, levels and level changes. now: the sample at the moment shown. */
export default function Results({ doc, now, seek, watching }: { doc: Doc; now: Sample; seek: (t: number) => void; watching: boolean }) {
  const name = (id: string) => doc.zoneNames[id] ?? id, events = changes(doc.samples);
  const most = (id: string) => Math.max(...doc.samples.map((s) => s.zones.find((x) => x.zoneId === id)?.count ?? 0));
  return <>
    <table><caption>At {clock(now.t * 1000)}</caption><thead><tr><th>Zone</th><th>People counted</th><th>Densest spot, last 5 s</th><th>Level</th><th>Forecast</th><th>Highest count</th></tr></thead><tbody>{now.zones.map((z) => (
      <tr key={z.zoneId}><td>{name(z.zoneId)}</td><td className="num">{z.count ?? "Not known"}</td><td className="num">{z.density === null ? "Not known" : `${z.density.toFixed(1)}/m²`}</td><td><LevelTag level={z.level} /></td>
        <td>{forecast(z)}</td><td className="num">{most(z.zoneId)}</td></tr>))}</tbody></table>
    <p className="warn">In a dense crowd people hide each other, so the real number is usually higher than the count. Do not use a normal level as proof that an area is safe.</p>
    <CountChart doc={doc} now={now} name={name} />
    <div className="two">
      <section><h2>Level changes</h2>{events.length ? <ul className="log">{events.map((c, i) => <li key={i}><button className="link num" onClick={() => seek(c.t)}>{clock(c.t * 1000)}</button><span>{name(c.zone.zoneId)}: {c.worse ? "" : "back to "}{LEVEL_TEXT[c.zone.level]}{c.worse && c.zone.reasons.length > 0 && <small> {c.zone.reasons.join(" ")}</small>}</span></li>)}</ul> : <p>Every zone stayed normal.</p>}</section>
      {watching && <HandCheck doc={doc} now={now} name={name} />}
    </div>
  </>;
}

type Name = (id: string) => string;
function CountChart({ doc, now, name }: { doc: Doc; now: Sample; name: Name }) {
  return (
    <figure><figcaption>People counted in each zone</figcaption><ResponsiveContainer width="100%" height={220}><LineChart data={doc.samples.map((s) => ({ t: s.t, ...Object.fromEntries(s.zones.map((z) => [z.zoneId, z.count])) }))} margin={{ top: 8, right: 16, left: 0, bottom: 4 }}>
      <CartesianGrid stroke="#2a343c" vertical={false} /><XAxis dataKey="t" type="number" domain={[0, "dataMax"]} tickFormatter={(x) => clock(x * 1000)} tick={{ fill: "#a9b6bf", fontSize: 11 }} stroke="#3d4a54" /><YAxis width={48} allowDecimals={false} tick={{ fill: "#a9b6bf", fontSize: 11 }} stroke="#3d4a54" />
      <Tooltip contentStyle={{ background: "#12181d", border: "1px solid #3d4a54" }} labelFormatter={(x) => clock(Number(x) * 1000)} /><Legend wrapperStyle={{ fontSize: 12 }} /><ReferenceLine x={now.t} stroke="#ffd9a6" />
      {doc.areas.map(({ zoneId: id }, i) => <Line key={id} dataKey={id} name={name(id)} stroke={SERIES[i % 4]} strokeDasharray={i > 3 ? "4 3" : ""} strokeWidth={2} dot={false} isAnimationActive={false} />)}
    </LineChart></ResponsiveContainer></figure>
  );
}

/** Compares the count with one made by eye. */
function HandCheck({ doc, now, name }: { doc: Doc; now: Sample; name: Name }) {
  const ids = doc.areas.map((a) => a.zoneId);
  const [mine, setMine] = useState("");
  const [zone, setZone] = useState(ids[0]);
  const [checks, setChecks] = useState<{ t: number; zoneId: string; mine: number; counted: number }[]>([]);
  const counted = now.zones.find((z) => z.zoneId === zone)?.count ?? null;
  const compare = () => {
    if (counted === null) return;
    setChecks([...checks, { t: now.t, zoneId: zone, mine: Number(mine), counted }]);
    setMine("");
  };
  const off = checks.reduce((s, c) => s + Math.abs(c.mine - c.counted), 0) / checks.length;
  return (
    <section><h2>Check it by hand</h2><p>Pause the video, count the people standing inside a marked area yourself, and enter the number.</p>
      <form className="row" onSubmit={(e) => { e.preventDefault(); compare(); }}>
        <label>Zone <select value={zone} onChange={(e) => setZone(e.target.value)}>{ids.map((id) => <option key={id} value={id}>{name(id)}</option>)}</select></label>
        <label>My count<input type="number" min={0} required value={mine} onChange={(e) => setMine(e.target.value)} /></label><button disabled={counted === null}>Compare</button></form>
      {checks.length > 0 && <><ul className="log">{checks.map((c, i) => <li key={i}><span className="num">{clock(c.t * 1000)}</span><span>{name(c.zoneId)}: you {c.mine}, CrowdSafe {c.counted}</span></li>)}</ul>
        <p>Average difference: <strong>{off.toFixed(1)} people</strong> over {checks.length} {checks.length === 1 ? "check" : "checks"}. These checks are not saved.</p></>}</section>
  );
}
