import { useCallback, useEffect, useState } from "react";
import { get, post } from "../api";
import { can, Dialog, Empty, Failed, Loading, useLoad } from "../components/ui";
import { useStore } from "../store";
import type { ValidationResult, Venue } from "../types";
import Canvas, { type Graph, type Shown } from "./Canvas";
import { commit, dist, PROVISIONAL, redo, rescale, scaleFrom, start, undo, type History, type P } from "./geometry";
import Properties from "./Properties";
import { draw, duplicate, edit, find, KINDS, LINES, pointsOf, remove, reshape, TOOLS, type Sel, type Tool } from "./shapes";
import useAutosave from "./useAutosave";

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

/** The blueprint's size in pixels, once it has loaded. */
function useImageSize(url: string) {
  const [image, setImage] = useState<{ w: number; h: number } | null>(null);
  useEffect(() => {
    if (!url) { setImage(null); return; }
    const i = new Image();
    i.onload = () => setImage({ w: i.naturalWidth || 1000, h: i.naturalHeight || 600 });
    i.src = url;
  }, [url]);
  return image;
}

interface Actions { undo: () => void; redo: () => void; duplicate: () => void; remove: () => void; finish: () => void; cancel: () => void }
function useShortcuts(editable: boolean, a: Actions) {
  useEffect(() => {
    const key = (e: KeyboardEvent) => {
      if ((e.target as HTMLElement).closest("input,select,textarea,dialog")) return;
      const withCtrl: Record<string, () => void> = { z: e.shiftKey ? a.redo : a.undo, y: a.redo, d: a.duplicate };
      const act = e.ctrlKey || e.metaKey ? withCtrl[e.key.toLowerCase()] : undefined;
      if (act) { e.preventDefault(); if (editable) act(); }
      else if (e.key === "Escape") a.cancel();
      else if (e.key === "Enter") a.finish();
      else if ((e.key === "Delete" || e.key === "Backspace") && editable) a.remove();
    };
    addEventListener("keydown", key);
    return () => removeEventListener("keydown", key);
  });
}

function Drawing({ first, reload }: { first: Venue; reload: () => void }) {
  const { user, say } = useStore();
  const editable = can(user?.role, "operator");
  const [h, setH] = useState<History<Venue>>(() => start(first));
  const v = h.now;
  const [tool, setTool] = useState<Tool>("select");
  const [draft, setDraft] = useState<P[]>([]);
  const [sel, setSel] = useState<Sel | null>(null);
  const [snapOn, setSnap] = useState(true);
  const [show, setShow] = useState<Shown>({ blueprint: true, zones: true, obstacles: true, doors: true });
  const [graph, setGraph] = useState<Graph | null>(null);
  const [scaleLine, setScaleLine] = useState<P[] | null>(null);
  const image = useImageSize(v.blueprintUrl), mpp = v.metresPerPixel ?? PROVISIONAL;
  const { saved, check, save, touch, stamp } = useAutosave(v, editable);
  const change = useCallback((next: Venue) => { setH((x) => commit(x, next)); touch(); setGraph(null); }, [touch]);

  const step = (fn: typeof undo) => { setH((x) => fn(x)); touch(); setSel(null); setGraph(null); };
  const put = ([next, s]: [Venue, Sel]) => { change(next); setSel(s); };
  const removeShape = () => { if (sel) { change(remove(v, sel)); setSel(null); } };
  const copyShape = () => { if (sel) put(duplicate(v, sel)); };
  const finish = (points: P[]) => {
    setDraft([]);
    if (tool === "calibrate") { setScaleLine(points); return; }
    if (tool !== "select") put(draw(v, tool, points));
    setTool("select");
  };
  const choose = (t: Tool) => { setTool(t); setDraft([]); setSel(null); };
  const actions: Actions = { undo: () => step(undo), redo: () => step(redo), duplicate: copyShape, remove: removeShape, finish: () => { if (draft.length >= 3) finish(draft); }, cancel: () => choose("select") };
  useShortcuts(editable, actions);

  const addBlueprint = async (file: File) => {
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
  const setScale = (line: P[], metres: number) => {
    try { change(rescale(v, scaleFrom(line[0], line[1], mpp, metres), image ?? undefined)); say("Scale set."); } catch (e: any) { say(e.message, true); }
    setScaleLine(null);
    setTool("select");
  };
  const selected = find(v, sel), corners = selected && "polygonM" in selected ? pointsOf(selected).length : 0;

  return (
    <div className="drawing">
      <aside className="left" aria-label="Drawing tools">
        <section><h2>Draw</h2><div className="tools">{TOOLS.map(([t, n]) => <button key={t} aria-pressed={tool === t} disabled={!editable} onClick={() => choose(t)}>{n}</button>)}</div></section>
        <section><h2>Edit</h2><EditButtons actions={actions} canUndo={editable && h.past.length > 0} canRedo={editable && h.future.length > 0} canChange={editable && !!sel} />
          <label className="check"><input type="checkbox" checked={snapOn} onChange={(e) => setSnap(e.target.checked)} /> Snap to corners, edges and 0.5 m grid</label></section>
        <section><h2>Layers</h2>{LAYERS.map(([k, name]) => <label key={k} className="check"><input type="checkbox" checked={show[k]} onChange={(e) => setShow({ ...show, [k]: e.target.checked })} /> {name}</label>)}</section>
        <Files v={v} editable={editable} addBlueprint={addBlueprint} />
      </aside>
      <main className="centre">
        <div className="mapbar">
          <input aria-label="Venue name" className="title" value={v.name} disabled={!editable} onChange={(e) => change({ ...v, name: e.target.value || "Unnamed venue" })} />
          <Scale v={v} /><span className="spacer" />
          <SaveState saved={saved} reload={reload} />
        </div>
        <Canvas v={v} image={image} mpp={mpp} show={show} graph={graph} editable={editable} snapOn={snapOn} tool={tool} draft={draft} setDraft={setDraft} finish={finish} sel={sel} setSel={setSel} change={change} />
        <p className="help">{helpFor(tool, !!sel)}</p>
      </main>
      <aside className="right" aria-label="Properties and checks">
        {selected && sel ? <Properties key={sel.id} kind={sel.kind} o={selected} edit={(p) => change(edit(v, sel, p))} off={!editable} removeCorner={corners > 3 ? () => change(reshape(v, sel, (s) => s.slice(0, -1))) : undefined} /> : <section><h2>Properties</h2><p className="dim">Nothing selected.</p></section>}
        <Checks v={v} check={check} ready={!!check?.ok && saved === "saved"} graph={graph} setGraph={setGraph} setSel={setSel} />
      </aside>
      {scaleLine && <ScaleDialog onClose={() => setScaleLine(null)} now={dist(scaleLine[0], scaleLine[1])} known={!!v.metresPerPixel} apply={(m) => setScale(scaleLine, m)} />}
    </div>
  );
}

function EditButtons({ actions: a, canUndo, canRedo, canChange }: { actions: Actions; canUndo: boolean; canRedo: boolean; canChange: boolean }) {
  return <div className="buttons">
    <button onClick={a.undo} disabled={!canUndo} title="Ctrl+Z">Undo</button><button onClick={a.redo} disabled={!canRedo} title="Ctrl+Y">Redo</button>
    <button onClick={a.duplicate} disabled={!canChange} title="Ctrl+D">Duplicate</button><button onClick={a.remove} disabled={!canChange}>Delete</button></div>;
}

const Scale = ({ v }: { v: Venue }) => (
  <span className={v.metresPerPixel ? "dim" : "warn"}>{v.metresPerPixel ? `${v.widthM} × ${v.heightM} m, 1 px = ${v.metresPerPixel.toFixed(3)} m` : "Scale not set. Simulation is blocked."}</span>);

function SaveState({ saved, reload }: { saved: "saved" | "saving" | "unsaved" | "conflict"; reload: () => void }) {
  const text = { saved: "Saved", saving: "Saving", unsaved: "Unsaved changes", conflict: "Changed elsewhere" }[saved];
  return <><span role="status" className={saved === "conflict" ? "warn" : "dim"}>{text}</span>{saved === "conflict" && <button onClick={reload}>Reload venue</button>}</>;
}

const LAYERS: [keyof Shown, string][] = [["blueprint", "Blueprint"], ["zones", "Zones"], ["obstacles", "Walls and obstacles"], ["doors", "Exits and entrances"]];

function helpFor(tool: Tool, selected: boolean) {
  if (tool === "select") return selected ? "Drag corners to reshape, drag the shape to move it, or use a round handle to add a corner." : "Select a shape to edit it, or choose a tool.";
  if (tool === "calibrate") return "Click both ends of something whose real length you know.";
  return LINES.includes(tool) ? "Click the two ends." : "Click each corner. Click the first corner or press Enter to finish. Press Escape to cancel.";
}

function Files({ v, editable, addBlueprint }: { v: Venue; editable: boolean; addBlueprint: (f: File) => void }) {
  const { say, set } = useStore();
  const importVenue = async (file: File) => {
    try {
      const r = await post<Venue>("/venues", JSON.parse(await file.text()));
      set({ venueId: r.id });
      say("Venue imported as a new venue.");
    } catch (e: any) { say(e instanceof SyntaxError ? "This file is not valid JSON." : e.message, true); }
  };
  const upload = (file?: File) => {
    if (!file) return;
    if (file.size > 20 * 1024 * 1024) say("The blueprint must be 20 MB or smaller.", true);
    else if (file.name.endsWith(".json")) importVenue(file);
    else addBlueprint(file);
  };
  const exportVenue = () => {
    const a = document.createElement("a");
    a.href = URL.createObjectURL(new Blob([JSON.stringify(v, null, 1)], { type: "application/json" }));
    a.download = `${v.name.replace(/\W+/g, "-").toLowerCase()}.json`;
    a.click();
    URL.revokeObjectURL(a.href);
  };
  return <section><h2>Files</h2><label className="file">Upload blueprint or venue JSON<input type="file" accept=".png,.jpg,.jpeg,.svg,.json" disabled={!editable} onChange={(e) => { upload(e.target.files?.[0]); e.target.value = ""; }} /></label><button onClick={exportVenue}>Export venue JSON</button></section>;
}

interface ChecksProps { v: Venue; check: ValidationResult | null; ready: boolean; graph: Graph | null; setGraph: (g: Graph | null) => void; setSel: (s: Sel) => void }
function Checks({ v, check, ready, graph, setGraph, setSel }: ChecksProps) {
  const say = useStore((s) => s.say), problems = check?.findings ?? [];
  const show = (id: string) => { const kind = KINDS.find((k) => find(v, { kind: k, id })); if (kind) setSel({ kind, id }); };
  const toggle = () => (graph ? setGraph(null) : post<Graph>(`/venues/${v.id}/graph`).then(setGraph).catch((e) => say(e.message, true)));
  return (
    <section className="grow"><h2>Checks {check && <span className={check.ok ? "ok" : "warn"}>{check.ok ? "Ready to simulate" : "Needs fixing"}</span>}</h2>
      {check && <p className="dim">Open exits can pass {Math.round(check.totalExitCapacityPerMin)} people/min.</p>}
      {check && !problems.length && <Empty title="No problems found." />}
      <ul className="findings">{problems.map((f, i) => <li key={i} className={f.severity}><strong>{f.severity === "error" ? "Error" : "Warning"}</strong> <button className="link" disabled={!f.objectIds.length} onClick={() => show(f.objectIds[0])}>{f.message}</button></li>)}</ul>
      <button disabled={!ready} onClick={toggle}>{graph ? "Hide navigation graph" : "Build navigation grid and graph"}</button>
      {graph && <p className="dim">{graph.columns} × {graph.rows} cells of {graph.cellM} m, {Math.round(graph.walkableM2)} m² walkable, {graph.nodes.length} nodes, {graph.edges.length} links.</p>}
    </section>
  );
}

function ScaleDialog({ now, known, apply, onClose }: { now: number; known: boolean; apply: (m: number) => void; onClose: () => void }) {
  const [m, setM] = useState("");
  return <Dialog title="Set the scale" onClose={onClose}><form onSubmit={(e) => { e.preventDefault(); apply(Number(m)); }}>
    <label>Real distance between the two points, in metres<input autoFocus type="number" min="0.1" step="any" required value={m} onChange={(e) => setM(e.target.value)} /></label>
    {known && <p>It measures {now.toFixed(2)} m at the current scale. A new scale resizes every shape with the blueprint.</p>}
    <footer><button type="button" onClick={onClose}>Cancel</button><button className="primary">Set scale</button></footer></form></Dialog>;
}
