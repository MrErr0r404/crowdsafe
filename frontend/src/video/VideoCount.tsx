import { useEffect, useRef, useState } from "react";
import { CartesianGrid, Legend, Line, LineChart, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { del, get, post } from "../api";
import { can, Empty, Failed, LEVEL_TEXT, LevelTag, Loading, useLoad } from "../components/ui";
import { clock } from "../live/model";
import { SERIES } from "../sandbox/Sandbox";
import { useStore } from "../store";
import type { Venue, VideoArea } from "../types";
import { changes, sampleAt, type Sample } from "./model";

interface Doc { id: string; status: string; name: string; createdAt: string; venueName: string; zoneNames: Record<string, string>; areas: VideoArea[]; done: number; samples: Sample[]; error: string }
type Pt = [number, number];
interface Draft { corners: Pt[]; zoneId: string; a: string; b: string }
interface Check { t: number; zoneId: string; mine: number; counted: number }
const mid = (p: Pt, q: Pt): Pt => [(p[0] + q[0]) / 2, (p[1] + q[1]) / 2];

export default function VideoCount() {
  const { venueId, user, set, say } = useStore();
  const venues = useLoad(() => get<{ id: string; name: string }[]>("/venues"), []);
  const venue = useLoad(() => get<Venue>(`/venues/${venueId}`), [venueId]);
  const past = useLoad(() => get<{ id: string; status: string; createdAt: string; name: string }[]>("/videos"), []);
  const [file, setFile] = useState<{ file: File; url: string } | null>(null);
  const [size, setSize] = useState<Pt | null>(null);
  const [bad, setBad] = useState(false);
  const [areas, setAreas] = useState<Draft[]>([]);
  const [marking, setMarking] = useState<Pt[] | null>(null);
  const [cursor, setCursor] = useState<Pt | null>(null); // for marking with the keyboard
  const [doc, setDoc] = useState<Doc | null>(null);
  const [sending, setSending] = useState(false);
  const [error, setError] = useState("");
  const [t, setT] = useState(0);
  const [mine, setMine] = useState("");
  const [checkZone, setCheckZone] = useState("");
  const [checks, setChecks] = useState<Check[]>([]);
  const video = useRef<HTMLVideoElement>(null);

  useEffect(() => () => { if (file) URL.revokeObjectURL(file.url); }, [file]);
  useEffect(() => {
    if (doc?.status !== "running") return;
    const id = setTimeout(() => get<Doc>(`/videos/${doc.id}`).then((d) => { setDoc(d); if (d.status !== "running") past.reload(); }).catch((e) => setError(e.message)), 1500);
    return () => clearTimeout(id);
  }, [doc]);

  const reset = () => { setDoc(null); setChecks([]); setT(0); setError(""); };
  const choose = (f?: File) => { if (!f) return; reset(); setAreas([]); setMarking(null); setSize(null); setBad(false); setFile({ file: f, url: URL.createObjectURL(f) }); };
  const zones = (venue.data?.zones ?? []).filter((z) => z.type !== "stage" && z.type !== "restricted");
  const place = (p: Pt) => {
    if (!marking) return;
    const corners = [...marking, p];
    if (corners.length < 4) { setMarking(corners); return; }
    setAreas([...areas, { corners, zoneId: zones.find((z) => !areas.some((a) => a.zoneId === z.id))?.id ?? "", a: "", b: "" }]);
    setMarking(null);
    setCursor(null);
  };
  const keys = (e: React.KeyboardEvent) => {
    const by = { ArrowLeft: [-0.01, 0], ArrowRight: [0.01, 0], ArrowUp: [0, -0.01], ArrowDown: [0, 0.01] }[e.key];
    const at = cursor ?? [0.5, 0.5] as Pt;
    if (by) setCursor(at.map((v, i) => Math.min(1, Math.max(0, v + by[i] * (e.shiftKey ? 5 : 1)))) as Pt);
    else if (e.key === "Enter") place(at);
    else if (e.key === "Escape") setMarking(null);
    else return;
    e.preventDefault();
  };
  const ready = areas.length > 0 && areas.every((a) => a.zoneId && Number(a.a) >= 1 && Number(a.b) >= 1);
  const run = async () => {
    const form = new FormData();
    form.append("file", file!.file);
    form.append("setup", JSON.stringify({ venueId, areas: areas.map((a) => ({ zoneId: a.zoneId, corners: a.corners, sideAM: Number(a.a), sideBM: Number(a.b) })) }));
    setError("");
    setSending(true);
    try { reset(); setDoc(await post<Doc>("/videos", form)); } catch (e: any) { setError(e.message); } finally { setSending(false); }
  };
  const open = (id: string) => get<Doc>(`/videos/${id}`).then((d) => { reset(); setFile(null); setDoc(d); }).catch((e) => setError(e.message));
  const remove = () => doc && del(`/videos/${doc.id}`).then(() => { reset(); past.reload(); say("Video count deleted."); }).catch((e) => say(e.message, true));
  const seek = (x: number) => { setT(x); if (video.current) { video.current.pause(); video.current.currentTime = x; } };

  const samples = doc?.samples ?? [];
  const now = sampleAt(samples, t);
  const ids = doc?.areas.map((a) => a.zoneId) ?? [];
  const name = (id: string) => doc?.zoneNames[id] ?? id;
  const events = changes(samples);
  const shown = doc ? doc.areas.map((a) => a.corners as Pt[]) : areas.map((a) => a.corners);
  const zoneToCheck = ids.includes(checkZone) ? checkZone : ids[0];
  const counted = now?.zones.find((z) => z.zoneId === zoneToCheck)?.count ?? null;
  const [w, h] = size ?? [16, 9];
  const unit = Math.max(w, h) / 100;
  const line = (c: Pt[]) => c.map(([x, y]) => `${x * w},${y * h}`).join(" ");
  if (venues.error || venue.error) return <Failed error={venues.error || venue.error} retry={() => { venues.reload(); venue.reload(); }} />;

  return (
    <div className="page">
      <h1>Count people in a video</h1>
      <p>Counts people in a recorded video and applies the same risk levels and forecast as a simulated run. It stores counts and anonymous positions. It never recognises faces, and it deletes the uploaded video when counting ends.</p>
      <div className="row">
        <label>Venue <select value={venueId} disabled={!!doc || areas.length > 0} onChange={(e) => set({ venueId: e.target.value })}>{venues.data?.map((v) => <option key={v.id} value={v.id}>{v.name}</option>)}</select></label>
        <label>Video (MP4, MOV or WebM)<input type="file" accept="video/mp4,video/quicktime,video/webm" disabled={sending || doc?.status === "running" || !can(user?.role, "operator")} onChange={(e) => choose(e.target.files?.[0])} /></label>
        {(past.data?.length ?? 0) > 0 && <label>Earlier counts <select value="" disabled={sending || doc?.status === "running"} onChange={(e) => e.target.value && open(e.target.value)}><option value="">Open</option>{past.data!.map((p) => <option key={p.id} value={p.id}>{p.name}, {new Date(p.createdAt).toLocaleString()}, {p.status}</option>)}</select></label>}
      </div>
      {!file && !doc && <Empty title="No video open.">Use a fixed camera that looks down on the crowd. You need the real size of one rectangle of floor in the picture.</Empty>}
      {file && bad && <Failed error="This browser cannot play the video. Save it as MP4 (H.264) and try again." />}
      {file && !bad && <div className="videobox">
        <video ref={video} src={file.url} controls muted playsInline aria-label={file.file.name} onError={() => setBad(true)}
          onLoadedMetadata={(e) => { const v = e.currentTarget; if (v.videoWidth) setSize([v.videoWidth, v.videoHeight]); else setBad(true); }} onTimeUpdate={(e) => setT(e.currentTarget.currentTime)} />
        {size && <svg viewBox={`0 0 ${w} ${h}`} className={marking ? "marking" : ""} tabIndex={marking ? 0 : -1} role={marking ? "application" : "img"} onKeyDown={marking ? keys : undefined}
          aria-label={marking ? "Mark four corners. Click, or use the arrow keys and Enter." : "Marked areas and counted people"}
          onClick={(e) => { const r = e.currentTarget.getBoundingClientRect(); place([(e.clientX - r.left) / r.width, (e.clientY - r.top) / r.height]); }}>
          {shown.map((c, i) => <g key={i}><polygon points={line(c)} fill="none" stroke={SERIES[i % 4]} strokeWidth={unit * 0.4} />{!doc && ["A", "B"].map((s, k) => { const [x, y] = mid(c[k], c[k + 1]); return <text key={s} x={x * w} y={y * h} fontSize={unit * 3}>{s}</text>; })}</g>)}
          {marking && <><polyline points={line(marking)} fill="none" stroke="#ffd9a6" strokeWidth={unit * 0.4} />{marking.map((p, i) => <circle key={i} cx={p[0] * w} cy={p[1] * h} r={unit * 0.7} fill="#ffd9a6" />)}{cursor && <circle cx={cursor[0] * w} cy={cursor[1] * h} r={unit} fill="none" stroke="#fff" strokeWidth={unit * 0.3} />}</>}
          {doc && now?.people.map(([x, y], i) => <circle key={i} cx={x * w} cy={y * h} r={unit * 0.6} fill="#fff" stroke="#10161a" strokeWidth={unit * 0.2} />)}
        </svg>}
      </div>}
      {file && size && !bad && !doc && <>
        <h2>Mark the floor to watch</h2>
        <p>{marking ? `Click corner ${marking.length + 1} of 4, going around a rectangle on the floor.` : "Mark a rectangle of floor, such as a doorway, corridor or queue. Then enter its real size: side A is the first side you drew, side B the second."}</p>
        {areas.map((a, i) => {
          const edit = (p: Partial<Draft>) => setAreas(areas.map((x, k) => (k === i ? { ...x, ...p } : x)));
          return <div className="row" key={i}><label>Zone <select value={a.zoneId} onChange={(e) => edit({ zoneId: e.target.value })}>{zones.map((z) => <option key={z.id} value={z.id} disabled={areas.some((x, k) => k !== i && x.zoneId === z.id)}>{z.name}</option>)}</select></label>
            <label>Side A (m)<input type="number" min={1} max={200} step={0.1} value={a.a} onChange={(e) => edit({ a: e.target.value })} /></label><label>Side B (m)<input type="number" min={1} max={200} step={0.1} value={a.b} onChange={(e) => edit({ b: e.target.value })} /></label>
            <button onClick={() => setAreas(areas.filter((_, k) => k !== i))}>Remove</button></div>;
        })}
        <div className="buttons"><button disabled={sending || areas.length >= Math.min(zones.length, 8)} onClick={() => { setMarking(marking ? null : []); setCursor(null); }}>{marking ? "Cancel marking" : areas.length ? "Mark another area" : "Mark an area"}</button>
          <button className="primary" disabled={!ready || sending || !!marking || !can(user?.role, "operator")} onClick={run}>{sending ? "Sending the video" : "Count people"}</button></div>
      </>}
      {error && <Failed error={error} />}
      {doc?.status === "failed" && <Failed error={doc.error} />}
      {doc?.status === "running" && <><Loading what={doc.done ? `${Math.round(doc.done * 100)}% counted` : samples.length ? `${clock(samples.at(-1)!.t * 1000)} of video counted` : "Starting the person detector"} /><progress max={1} value={doc.done || undefined} /></>}
      {doc && now && <>
        <h2>{doc.name}, {doc.venueName}</h2>
        {!file && <label>Moment in the video: {clock(t * 1000)}<input type="range" min={0} max={samples.at(-1)!.t} step={1} value={t} onChange={(e) => setT(Number(e.target.value))} /></label>}
        <table><caption>At {clock(now.t * 1000)}</caption><thead><tr><th>Zone</th><th>People counted</th><th>Densest spot, last 5 s</th><th>Level</th><th>Forecast</th><th>Highest count</th></tr></thead><tbody>{now.zones.map((z) => (
          <tr key={z.zoneId}><td>{name(z.zoneId)}</td><td className="num">{z.count ?? "Not known"}</td><td className="num">{z.density === null ? "Not known" : `${z.density.toFixed(1)}/m²`}</td><td><LevelTag level={z.level} /></td>
            <td>{z.level === "unknown" ? "The picture is blank or covered" : z.timeToRedSec ? `High risk expected in ${Math.round(z.timeToRedSec)} s` : "No warning"}</td><td className="num">{Math.max(...samples.map((s) => s.zones.find((x) => x.zoneId === z.zoneId)?.count ?? 0))}</td></tr>))}</tbody></table>
        <p className="warn">In a dense crowd people hide each other, so the real number is usually higher than the count. Do not use a normal level as proof that an area is safe.</p>
        <figure><figcaption>People counted in each zone</figcaption><ResponsiveContainer width="100%" height={220}><LineChart data={samples.map((s) => ({ t: s.t, ...Object.fromEntries(s.zones.map((z) => [z.zoneId, z.count])) }))} margin={{ top: 8, right: 16, left: 0, bottom: 4 }}>
          <CartesianGrid stroke="#2a343c" vertical={false} /><XAxis dataKey="t" type="number" domain={[0, "dataMax"]} tickFormatter={(x) => clock(x * 1000)} tick={{ fill: "#a9b6bf", fontSize: 11 }} stroke="#3d4a54" /><YAxis width={48} allowDecimals={false} tick={{ fill: "#a9b6bf", fontSize: 11 }} stroke="#3d4a54" />
          <Tooltip contentStyle={{ background: "#12181d", border: "1px solid #3d4a54" }} labelFormatter={(x) => clock(Number(x) * 1000)} /><Legend wrapperStyle={{ fontSize: 12 }} /><ReferenceLine x={now.t} stroke="#ffd9a6" />
          {ids.map((id, i) => <Line key={id} dataKey={id} name={name(id)} stroke={SERIES[i % 4]} strokeDasharray={i > 3 ? "4 3" : ""} strokeWidth={2} dot={false} isAnimationActive={false} />)}
        </LineChart></ResponsiveContainer></figure>
        <div className="two">
          <section><h2>Level changes</h2>{events.length ? <ul className="log">{events.map((c, i) => <li key={i}><button className="link num" onClick={() => seek(c.t)}>{clock(c.t * 1000)}</button><span>{name(c.zone.zoneId)}: {c.worse ? "" : "back to "}{LEVEL_TEXT[c.zone.level]}{c.worse && c.zone.reasons.length > 0 && <small> {c.zone.reasons.join(" ")}</small>}</span></li>)}</ul> : <p>Every zone stayed normal.</p>}</section>
          {file && <section><h2>Check it by hand</h2><p>Pause the video, count the people standing inside a marked area yourself, and enter the number.</p>
            <form className="row" onSubmit={(e) => { e.preventDefault(); if (counted === null) return; setChecks([...checks, { t: now.t, zoneId: zoneToCheck, mine: Number(mine), counted }]); setMine(""); }}>
              <label>Zone <select value={zoneToCheck} onChange={(e) => setCheckZone(e.target.value)}>{ids.map((id) => <option key={id} value={id}>{name(id)}</option>)}</select></label>
              <label>My count<input type="number" min={0} required value={mine} onChange={(e) => setMine(e.target.value)} /></label><button disabled={counted === null}>Compare</button></form>
            {checks.length > 0 && <><ul className="log">{checks.map((c, i) => <li key={i}><span className="num">{clock(c.t * 1000)}</span><span>{name(c.zoneId)}: you {c.mine}, CrowdSafe {c.counted}</span></li>)}</ul>
              <p>Average difference: <strong>{(checks.reduce((s, c) => s + Math.abs(c.mine - c.counted), 0) / checks.length).toFixed(1)} people</strong> over {checks.length} {checks.length === 1 ? "check" : "checks"}. These checks are not saved.</p></>}</section>}
        </div>
      </>}
      {doc && doc.status !== "running" && <div className="buttons"><button onClick={reset}>{file ? "Change the marked areas" : "Close"}</button>{can(user?.role, "supervisor") && <button onClick={remove}>Delete this count</button>}</div>}
    </div>
  );
}
