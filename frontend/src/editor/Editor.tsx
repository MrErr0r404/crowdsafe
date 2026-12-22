import { useCallback, useEffect, useRef, useState, type PointerEvent as PE } from "react";
import { get, post, put } from "../api";
import { can, Dialog, Empty, Failed, Loading, useLoad } from "../components/ui";
import { useStore } from "../store";
import type { Entrance, Exit, Obstacle, ValidationResult, Venue, Zone } from "../types";
import { area, commit, dist, newId, PROVISIONAL, redo, rescale, scaleFrom, snap, start, undo, type History, type P } from "./geometry";

type Kind = "zones" | "exits" | "entrances" | "obstacles";
type Sel = { kind: Kind; id: string } | null;
const TOOLS = [
  ["select", "Select and edit"], ["calibrate", "Set scale"], ["walkable", "Zone"], ["corridor", "Corridor"], ["stairs", "Stairs"], ["assembly", "Assembly point"],
  ["assistance", "Assistance point"], ["stage", "Stage"], ["restricted", "Closed area"], ["wall", "Wall"], ["barrier", "Barrier"], ["obstacle", "Obstacle"], ["exit", "Exit"], ["entrance", "Entrance"],
] as const;
type Tool = (typeof TOOLS)[number][0];
const LINES: Tool[] = ["calibrate", "wall", "barrier", "exit", "entrance"];
const pts = (p: P[]) => p.map((q) => q.join(",")).join(" ");

export default function Editor() {
  const { venueId, set, user, say } = useStore();
  const venues = useLoad(() => get<{ id: string; name: string }[]>("/venues"), [venueId]);
  const create = async () => {
    try {
      const v = await post<Venue>("/venues", { name: "New venue", widthM: 60, heightM: 40, metresPerPixel: null });
      set({ venueId: v.id });
    } catch (e: any) { say(e.message, true); }
  };
  const load = useLoad(() => get<Venue>(`/venues/${venueId}`), [venueId]);
  return (
    <div className="editor">
      <div className="bar">
        <label>Venue <select value={venueId} onChange={(e) => set({ venueId: e.target.value })}>{venues.data?.map((v) => <option key={v.id} value={v.id}>{v.name}</option>)}</select></label>
        <button onClick={create} disabled={!can(user?.role, "operator")}>New venue</button>
      </div>
      {load.error ? <Failed error={load.error} retry={load.reload} /> : load.data?.id !== venueId ? <Loading what="Loading venue" /> :
        <Drawing key={load.data.id + load.data.createdAt} first={load.data} reload={load.reload} />}
    </div>
  );
}

function Drawing({ first, reload }: { first: Venue; reload: () => void }) {
  const { user, say } = useStore();
  const editable = can(user?.role, "operator");
  const [h, setH] = useState<History<Venue>>(() => start(first));
  const v = h.now;
  const [tool, setTool] = useState<Tool>("select");
  const [draft, setDraft] = useState<P[]>([]);
  const [cursor, setCursor] = useState<P | null>(null);
  const [sel, setSel] = useState<Sel>(null);
  const [snapOn, setSnap] = useState(true);
  const [show, setShow] = useState({ blueprint: true, zones: true, obstacles: true, doors: true });
  const [check, setCheck] = useState<ValidationResult | null>(null);
  const [graph, setGraph] = useState<any>(null);
  const [saved, setSaved] = useState<"saved" | "saving" | "unsaved" | "conflict">("saved");
  const [scaleLine, setScaleLine] = useState<[P, P] | null>(null);
  const [image, setImage] = useState<{ w: number; h: number } | null>(null);
  const svg = useRef<SVGSVGElement>(null);
  const stamp = useRef(first.updatedAt);
  const drag = useRef<{ index: number; from: P; base: Venue } | null>(null);
  const [live, setLive] = useState<Venue | null>(null); // while dragging
  const shown = live ?? v;
  const mpp = v.metresPerPixel ?? PROVISIONAL;
  const change = useCallback((next: Venue) => { setH((x) => commit(x, next)); setSaved("unsaved"); setGraph(null); }, []);

  // Autosave one request at a time, 1.2 s after the last change.
  const saving = useRef(false);
  const latest = useRef(v);
  latest.current = v;
  const save = useCallback(async () => {
    if (saving.current) return;
    saving.current = true;
    const sent = latest.current;
    setSaved("saving");
    try {
      const r = await put<Venue>(`/venues/${sent.id}`, { ...sent, updatedAt: stamp.current });
      stamp.current = r.updatedAt;
      setSaved(latest.current === sent ? "saved" : "unsaved");
      setCheck(await post<ValidationResult>(`/venues/${sent.id}/validate`));
    } catch (e: any) {
      setSaved(e.code === "EDIT_CONFLICT" ? "conflict" : "unsaved");
      say(e.message, true);
    } finally { saving.current = false; }
  }, [say]);
  useEffect(() => {
    if (saved !== "unsaved" || !editable) return;
    const t = setTimeout(save, 1200);
    return () => clearTimeout(t);
  }, [saved, v, save, editable]);
  useEffect(() => { post<ValidationResult>(`/venues/${first.id}/validate`).then(setCheck).catch(() => {}); }, [first.id]);
  useEffect(() => {
    const warn = (e: BeforeUnloadEvent) => { if (saved === "unsaved" || saved === "saving") e.preventDefault(); };
    addEventListener("beforeunload", warn);
    return () => removeEventListener("beforeunload", warn);
  }, [saved]);
  useEffect(() => {
    if (!v.blueprintUrl) { setImage(null); return; }
    const i = new Image();
    i.onload = () => setImage({ w: i.naturalWidth || 1000, h: i.naturalHeight || 600 });
    i.src = v.blueprintUrl;
  }, [v.blueprintUrl]);

  const step = (fn: typeof undo) => { setH((x) => fn(x)); setSaved("unsaved"); setSel(null); setGraph(null); };
  const remove = () => { if (sel) { change({ ...v, [sel.kind]: (v[sel.kind] as { id: string }[]).filter((o) => o.id !== sel.id) }); setSel(null); } };
  const duplicate = () => {
    if (!sel) return;
    const o = (v[sel.kind] as any[]).find((x) => x.id === sel.id), id = newId(v, sel.kind.slice(0, -1)), off = (p: P): P => [p[0] + 2, p[1] + 2];
    const copy = { ...o, id, name: `${o.name || o.id} copy`, ...(o.polygonM ? { polygonM: o.polygonM.map(off) } : { segmentM: o.segmentM.map(off) }) };
    change({ ...v, [sel.kind]: [...(v[sel.kind] as any[]), copy] });
    setSel({ kind: sel.kind, id });
  };
  const finish = (points: P[]) => {
    setDraft([]);
    if (tool === "calibrate") { setScaleLine(points as [P, P]); return; }
    const seg = points.slice(0, 2) as [P, P], len = Math.round(dist(seg[0], seg[1]) * 10) / 10;
    if (tool === "exit") {
      const id = newId(v, "exit");
      change({ ...v, exits: [...v.exits, { id, venueId: v.id, name: `Exit ${v.exits.length + 1}`, segmentM: seg, widthM: len, flowRatePerMPerMin: 60, conditionFactor: 1, capacityPerMin: 0, capacityOverridePerMin: null, overrideReason: "", status: "open", stepFree: true }] });
      setSel({ kind: "exits", id });
    } else if (tool === "entrance") {
      const id = newId(v, "gate");
      change({ ...v, entrances: [...v.entrances, { id, name: `Gate ${v.entrances.length + 1}`, segmentM: seg, ratePerMin: 120 }] });
      setSel({ kind: "entrances", id });
    } else if (tool === "wall" || tool === "barrier" || tool === "obstacle") {
      const id = newId(v, tool);
      change({ ...v, obstacles: [...v.obstacles, { id, name: `${tool[0].toUpperCase()}${tool.slice(1)} ${v.obstacles.length + 1}`, kind: tool, polygonM: points, thicknessM: 0.3 }] });
      setSel({ kind: "obstacles", id });
    } else {
      const id = newId(v, "zone"), type = tool as Zone["type"], a = area(points);
      const label = TOOLS.find((t) => t[0] === tool)![1];
      change({ ...v, zones: [...v.zones, { id, venueId: v.id, name: type === "walkable" ? `Zone ${String.fromCharCode(65 + v.zones.filter((z) => z.type === "walkable").length % 26)}` : label, polygonM: points, type, areaM2: a, capacity: type === "stage" || type === "restricted" ? 0 : Math.round(a * 2), densityProfile: "moving", stepFree: type !== "stairs", slopePct: 0 }] });
      setSel({ kind: "zones", id });
    }
    setTool("select");
  };

  useEffect(() => {
    const key = (e: KeyboardEvent) => {
      if ((e.target as HTMLElement).closest("input,select,textarea,dialog")) return;
      const z = e.key.toLowerCase();
      if ((e.ctrlKey || e.metaKey) && z === "z") { e.preventDefault(); if (editable) step(e.shiftKey ? redo : undo); }
      else if ((e.ctrlKey || e.metaKey) && z === "y") { e.preventDefault(); if (editable) step(redo); }
      else if ((e.ctrlKey || e.metaKey) && z === "d") { e.preventDefault(); if (editable) duplicate(); }
      else if (e.key === "Escape") { setDraft([]); setTool("select"); setSel(null); }
      else if (e.key === "Enter" && draft.length >= 3) finish(draft);
      else if ((e.key === "Delete" || e.key === "Backspace") && editable) remove();
    };
    addEventListener("keydown", key);
    return () => removeEventListener("keydown", key);
  });

  const W = Math.max(shown.widthM, image && show.blueprint ? image.w * mpp : 0), H = Math.max(shown.heightM, image && show.blueprint ? image.h * mpp : 0), pad = Math.max(W, H) * 0.04;
  const unit = Math.max(W, H) / 900; // about one screen pixel in metres
  const where = (e: { clientX: number; clientY: number }, skip?: P): P => {
    const m = svg.current!.getScreenCTM()!.inverse(), q = new DOMPoint(e.clientX, e.clientY).matrixTransform(m);
    const shapes = [...v.zones, ...v.obstacles].map((o) => o.polygonM as P[]).map((s) => (skip ? s.filter((x) => dist(x, skip) > 0.01) : s)).filter((s) => s.length);
    const p = snap([q.x, q.y], shapes, 9 * unit, snapOn && tool !== "calibrate");
    return [Math.max(0, Math.min(W, p[0])), Math.max(0, Math.min(H, p[1]))];
  };
  const click = (e: PE) => {
    if (e.button || !editable) return;
    if (tool === "select") { setSel(null); return; }
    const p = where(e);
    if (draft.length >= 3 && dist(p, draft[0]) < 9 * unit) { finish(draft); return; }
    if (draft.length && dist(p, draft[draft.length - 1]) < 0.05) { if (draft.length >= 3) finish(draft); return; }
    const next = [...draft, p];
    if (LINES.includes(tool) && next.length === 2) finish(next);
    else setDraft(next);
  };
  const points = (o: any): P[] => o.polygonM ?? o.segmentM;
  const withPoints = (base: Venue, s: NonNullable<Sel>, f: (p: P[]) => P[]): Venue => ({
    ...base, [s.kind]: (base[s.kind] as any[]).map((o) => (o.id === s.id ? { ...o, [o.polygonM ? "polygonM" : "segmentM"]: f(points(o)) } : o)) });
  const grab = (e: PE, index: number) => {
    if (!sel || !editable) return;
    e.stopPropagation();
    (e.target as Element).setPointerCapture(e.pointerId);
    drag.current = { index, from: where(e), base: v };
  };
  const moveTo = (e: PE) => {
    const d = drag.current;
    if (!d || !sel) { if (tool !== "select") setCursor(where(e)); return; }
    const orig = points((d.base[sel.kind] as any[]).find((o) => o.id === sel.id));
    const p = where(e, d.index >= 0 ? orig[d.index] : undefined);
    setLive(withPoints(d.base, sel, (q) => (d.index >= 0 ? q.map((x, i) => (i === d.index ? p : x)) : q.map((x): P => [x[0] + p[0] - d.from[0], x[1] + p[1] - d.from[1]]))));
  };
  const drop = () => { if (live) change(live); setLive(null); drag.current = null; };

  const upload = async (file: File | undefined) => {
    if (!file) return;
    if (file.size > 20 * 1024 * 1024) { say("The blueprint must be 20 MB or smaller.", true); return; }
    if (file.name.endsWith(".json")) {
      try {
        const doc = JSON.parse(await file.text());
        const r = await post<Venue>("/venues", doc);
        useStore.getState().set({ venueId: r.id });
        say("Venue imported as a new venue.");
      } catch (e: any) { say(e instanceof SyntaxError ? "This file is not valid JSON." : e.message, true); }
      return;
    }
    if (saved !== "saved") await save();
    const f = new FormData();
    f.append("file", file);
    try {
      const r = await post<Venue>(`/venues/${v.id}/blueprint`, f);
      stamp.current = r.updatedAt;
      setH((x) => ({ ...x, now: { ...x.now, blueprintUrl: r.blueprintUrl } }));
      say("Blueprint added. Set the scale next.");
      setTool("calibrate");
    } catch (e: any) { say(e.message, true); }
  };
  const exportJson = () => {
    const a = document.createElement("a");
    a.href = URL.createObjectURL(new Blob([JSON.stringify(v, null, 1)], { type: "application/json" }));
    a.download = `${v.name.replace(/\W+/g, "-").toLowerCase()}.json`;
    a.click();
    URL.revokeObjectURL(a.href);
  };
  const selected = sel ? (v[sel.kind] as any[]).find((o) => o.id === sel.id) : null;
  const edit = (p: object) => sel && change({ ...v, [sel.kind]: (v[sel.kind] as any[]).map((o) => (o.id === sel.id ? { ...o, ...p } : o)) });
  const picking = (kind: Kind, id: string) => ({
    onPointerDown: (e: PE) => { if (tool !== "select") return; e.stopPropagation(); if (sel?.id === id) grab(e, -1); else setSel({ kind, id }); },
    className: sel?.id === id ? "sel" : "",
  });
  const hot = selected ? points((shown[sel!.kind] as any[]).find((o) => o.id === sel!.id) ?? selected) : [];
  const problems = check?.findings ?? [];

  return (
    <div className="drawing">
      <aside className="left" aria-label="Drawing tools">
        <section><h2>Draw</h2><div className="tools">{TOOLS.map(([t, n]) => <button key={t} aria-pressed={tool === t} disabled={!editable} onClick={() => { setTool(t); setDraft([]); setSel(null); }}>{n}</button>)}</div></section>
        <section><h2>Edit</h2><div className="buttons">
          <button onClick={() => step(undo)} disabled={!h.past.length || !editable} title="Ctrl+Z">Undo</button><button onClick={() => step(redo)} disabled={!h.future.length || !editable} title="Ctrl+Y">Redo</button>
          <button onClick={duplicate} disabled={!sel || !editable} title="Ctrl+D">Duplicate</button><button onClick={remove} disabled={!sel || !editable}>Delete</button></div>
          <label className="check"><input type="checkbox" checked={snapOn} onChange={(e) => setSnap(e.target.checked)} /> Snap to corners, edges and 0.5 m grid</label></section>
        <section><h2>Layers</h2>{(["blueprint", "zones", "obstacles", "doors"] as const).map((k) => <label key={k} className="check"><input type="checkbox" checked={show[k]} onChange={(e) => setShow({ ...show, [k]: e.target.checked })} /> {{ blueprint: "Blueprint", zones: "Zones", obstacles: "Walls and obstacles", doors: "Exits and entrances" }[k]}</label>)}</section>
        <section><h2>Files</h2><label className="file">Upload blueprint or venue JSON<input type="file" accept=".png,.jpg,.jpeg,.svg,.json" disabled={!editable} onChange={(e) => { upload(e.target.files?.[0]); e.target.value = ""; }} /></label><button onClick={exportJson}>Export venue JSON</button></section>
      </aside>
      <main className="centre">
        <div className="mapbar">
          <input aria-label="Venue name" className="title" value={v.name} disabled={!editable} onChange={(e) => change({ ...v, name: e.target.value || "Unnamed venue" })} />
          <span className={v.metresPerPixel ? "dim" : "warn"}>{v.metresPerPixel ? `${v.widthM} × ${v.heightM} m, 1 px = ${v.metresPerPixel.toFixed(3)} m` : "Scale not set. Simulation is blocked."}</span><span className="spacer" />
          <span role="status" className={saved === "conflict" ? "warn" : "dim"}>{{ saved: "Saved", saving: "Saving", unsaved: "Unsaved changes", conflict: "Changed elsewhere" }[saved]}</span>
          {saved === "conflict" && <button onClick={reload}>Reload venue</button>}
        </div>
        <svg ref={svg} className={`canvas ${tool === "select" ? "" : "placing"}`} viewBox={`${-pad} ${-pad} ${W + 2 * pad} ${H + 2 * pad}`} onPointerDown={click} onPointerMove={moveTo} onPointerUp={drop} role="application" aria-label={`Drawing of ${v.name}`}>
          <rect x={0} y={0} width={shown.widthM} height={shown.heightM} className="sheet" />
          {show.blueprint && v.blueprintUrl && image && <image href={v.blueprintUrl} width={image.w * mpp} height={image.h * mpp} opacity={0.3} preserveAspectRatio="none" />}
          {show.zones && shown.zones.map((z) => <g key={z.id} {...picking("zones", z.id)}><polygon points={pts(z.polygonM as P[])} className={`zone ${z.type}`} strokeWidth={1.6 * unit} />
            <text x={mid(z.polygonM as P[])[0]} y={mid(z.polygonM as P[])[1]} fontSize={12 * unit}>{z.name}</text></g>)}
          {graph && graph.edges.map((e: any, i: number) => { const a = graph.nodes.find((n: any) => n.id === e.a).pos, b = graph.nodes.find((n: any) => n.id === e.b).pos; return <line key={i} x1={a[0]} y1={a[1]} x2={b[0]} y2={b[1]} className="edge" strokeWidth={unit} />; })}
          {graph && graph.nodes.map((n: any) => <circle key={n.id} cx={n.pos[0]} cy={n.pos[1]} r={4 * unit} className={`node ${n.kind}`} />)}
          {show.obstacles && shown.obstacles.map((o) => <g key={o.id} {...picking("obstacles", o.id)}>{o.polygonM.length === 2 ? <polyline points={pts(o.polygonM as P[])} className="wall" strokeWidth={Math.max(o.thicknessM, 3.5 * unit)} /> : <polygon points={pts(o.polygonM as P[])} className="block" strokeWidth={unit} />}</g>)}
          {show.doors && [...shown.exits.map((e) => ["exits", e] as const), ...shown.entrances.map((e) => ["entrances", e] as const)].map(([k, e]) => <g key={e.id} {...picking(k, e.id)}><polyline points={pts(e.segmentM as P[])} className={k === "exits" ? "exit" : "gate"} strokeWidth={7 * unit} />
            <text x={Math.max(45 * unit, Math.min(shown.widthM - 45 * unit, mid(e.segmentM as P[])[0]))} y={mid(e.segmentM as P[])[1] + (mid(e.segmentM as P[])[1] > shown.heightM / 2 ? -11 : 18) * unit} fontSize={11 * unit}>{e.name}</text></g>)}
          {editable && hot.map((p, i) => <rect key={i} x={p[0] - 5 * unit} y={p[1] - 5 * unit} width={10 * unit} height={10 * unit} className="handle" strokeWidth={1.5 * unit} onPointerDown={(e) => grab(e, i)} />)}
          {editable && sel && selected?.polygonM?.length > 2 && hot.map((p, i) => { const q = hot[(i + 1) % hot.length], m: P = [(p[0] + q[0]) / 2, (p[1] + q[1]) / 2]; return <circle key={`m${i}`} cx={m[0]} cy={m[1]} r={4 * unit} className="add" strokeWidth={unit} onPointerDown={(e) => { e.stopPropagation(); change(withPoints(v, sel, (s) => [...s.slice(0, i + 1), m, ...s.slice(i + 1)])); }}><title>Add a corner</title></circle>; })}
          {draft.length > 0 && <polyline points={pts(cursor ? [...draft, cursor] : draft)} className="draft" strokeWidth={2 * unit} />}
          {tool !== "select" && cursor && <circle cx={cursor[0]} cy={cursor[1]} r={4 * unit} className="cursor" />}
        </svg>
        <p className="help">{tool === "select" ? (sel ? "Drag corners to reshape, drag the shape to move it, or use a round handle to add a corner." : "Select a shape to edit it, or choose a tool.") : tool === "calibrate" ? "Click both ends of something whose real length you know." : LINES.includes(tool) ? "Click the two ends." : "Click each corner. Click the first corner or press Enter to finish. Press Escape to cancel."}</p>
      </main>
      <aside className="right" aria-label="Properties and checks">
        {selected ? <Properties key={sel!.id} kind={sel!.kind} o={selected} edit={edit} off={!editable} removeCorner={selected.polygonM?.length > 3 ? () => change(withPoints(v, sel!, (s) => s.slice(0, -1))) : undefined} /> : <section><h2>Properties</h2><p className="dim">Nothing selected.</p></section>}
        <section className="grow"><h2>Checks {check && <span className={check.ok ? "ok" : "warn"}>{check.ok ? "Ready to simulate" : "Needs fixing"}</span>}</h2>
          {check && <p className="dim">Open exits can pass {Math.round(check.totalExitCapacityPerMin)} people/min.</p>}
          {check && !problems.length && <Empty title="No problems found." />}
          <ul className="findings">{problems.map((f, i) => <li key={i} className={f.severity}><strong>{f.severity === "error" ? "Error" : "Warning"}</strong> <button className="link" disabled={!f.objectIds.length} onClick={() => { for (const k of ["zones", "exits", "entrances", "obstacles"] as Kind[]) if ((v[k] as { id: string }[]).some((o) => o.id === f.objectIds[0])) setSel({ kind: k, id: f.objectIds[0] }); }}>{f.message}</button></li>)}</ul>
          <button disabled={!check?.ok || saved !== "saved"} onClick={() => graph ? setGraph(null) : post(`/venues/${v.id}/graph`).then(setGraph).catch((e) => say(e.message, true))}>{graph ? "Hide navigation graph" : "Build navigation grid and graph"}</button>
          {graph && <p className="dim">{graph.columns} × {graph.rows} cells of {graph.cellM} m, {Math.round(graph.walkableM2)} m² walkable, {graph.nodes.length} nodes, {graph.edges.length} links.</p>}
        </section>
      </aside>
      {scaleLine && <ScaleDialog onClose={() => setScaleLine(null)} now={dist(...scaleLine)} known={!!v.metresPerPixel} apply={(m) => {
        try { change(rescale(v, scaleFrom(scaleLine[0], scaleLine[1], mpp, m), image ?? undefined)); say("Scale set."); } catch (e: any) { say(e.message, true); }
        setScaleLine(null); setTool("select");
      }} />}
    </div>
  );
}

const mid = (p: P[]): P => { const b = p.reduce((a, [x, y]) => [Math.min(a[0], x), Math.min(a[1], y), Math.max(a[2], x), Math.max(a[3], y)], [1e9, 1e9, -1e9, -1e9]); return [(b[0] + b[2]) / 2, (b[1] + b[3]) / 2]; };

function ScaleDialog({ now, known, apply, onClose }: { now: number; known: boolean; apply: (m: number) => void; onClose: () => void }) {
  const [m, setM] = useState("");
  return <Dialog title="Set the scale" onClose={onClose}><form onSubmit={(e) => { e.preventDefault(); apply(Number(m)); }}>
    <label>Real distance between the two points, in metres<input autoFocus type="number" min="0.1" step="any" required value={m} onChange={(e) => setM(e.target.value)} /></label>
    {known && <p>It measures {now.toFixed(2)} m at the current scale. A new scale resizes every shape with the blueprint.</p>}
    <footer><button type="button" onClick={onClose}>Cancel</button><button className="primary">Set scale</button></footer></form></Dialog>;
}

function Properties({ kind, o, edit, off, removeCorner }: { kind: Kind; o: any; edit: (p: object) => void; off: boolean; removeCorner?: () => void }) {
  const [override, setOverride] = useState({ v: o.capacityOverridePerMin ?? "", r: o.overrideReason ?? "" });
  const num = (k: string, label: string, p: object = {}) => <label>{label}<input type="number" disabled={off} value={o[k]} step="any" {...p} onChange={(e) => e.target.value !== "" && edit({ [k]: Number(e.target.value) })} /></label>;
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
      {kind === "exits" && <>
        {num("widthM", "Clear width, m", { min: 0 })}
        {num("flowRatePerMPerMin", "Flow rate, people/m/min", { min: 1, max: e.stepFree ? 82 : 66 })}
        {num("conditionFactor", "Condition factor, 0 to 1", { min: 0, max: 1, step: 0.05 })}
        <p>Capacity <strong className="num">{Math.round(e.capacityOverridePerMin ?? e.widthM * e.flowRatePerMPerMin * e.conditionFactor)}/min</strong>{e.capacityOverridePerMin !== null && " (override)"}</p>
        <label>Status<select disabled={off} value={e.status} onChange={(ev) => edit({ status: ev.target.value })}>{["open", "restricted", "blocked", "reserve"].map((t) => <option key={t}>{t}</option>)}</select></label>
        <label className="check"><input type="checkbox" disabled={off} checked={e.stepFree} onChange={(ev) => edit({ stepFree: ev.target.checked, flowRatePerMPerMin: ev.target.checked ? 60 : 48 })} /> Step-free</label>
        <details><summary>Override the capacity</summary><form onSubmit={(ev) => { ev.preventDefault(); edit(override.v === "" ? { capacityOverridePerMin: null, overrideReason: "" } : { capacityOverridePerMin: Number(override.v), overrideReason: override.r }); }}>
          <label>People per minute<input type="number" min={0} value={override.v} disabled={off} onChange={(ev) => setOverride({ ...override, v: ev.target.value })} /></label>
          <label>Reason<input value={override.r} disabled={off} required={override.v !== ""} onChange={(ev) => setOverride({ ...override, r: ev.target.value })} /></label><button disabled={off}>{override.v === "" ? "Use computed capacity" : "Apply override"}</button></form></details></>}
      {kind === "entrances" && <>{num("ratePerMin", "Entry rate, people/min", { min: 0, max: 5000 })}<p className="dim">{dist(...(g.segmentM as [P, P])).toFixed(1)} m wide</p></>}
      {kind === "obstacles" && b.polygonM.length === 2 && num("thicknessM", "Thickness, m", { min: 0, max: 5 })}
      {removeCorner && <button disabled={off} onClick={removeCorner}>Remove last corner</button>}
    </section>
  );
}
