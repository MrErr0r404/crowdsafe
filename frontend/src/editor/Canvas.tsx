import { useRef, useState, type PointerEvent as PE } from "react";
import type { Venue } from "../types";
import { dist, snap, type P } from "./geometry";
import { find, LINES, pointsOf, reshape, type Kind, type Sel, type Tool } from "./shapes";

export interface Graph { columns: number; rows: number; cellM: number; walkableM2: number; nodes: { id: string; kind: string; pos: P }[]; edges: { a: string; b: string }[] }
export interface Shown { blueprint: boolean; zones: boolean; obstacles: boolean; doors: boolean }
interface Props {
  v: Venue; image: { w: number; h: number } | null; mpp: number; show: Shown; graph: Graph | null; editable: boolean; snapOn: boolean;
  tool: Tool; draft: P[]; setDraft: (p: P[]) => void; finish: (p: P[]) => void; sel: Sel | null; setSel: (s: Sel | null) => void; change: (v: Venue) => void;
}
type Pick = (kind: Kind, id: string) => { onPointerDown: (e: PE) => void; className: string };
const NO_PICTURE = { w: 0, h: 0 };
const pts = (p: P[]) => p.map((q) => q.join(",")).join(" ");
const mid = (p: P[]): P => { const b = p.reduce((a, [x, y]) => [Math.min(a[0], x), Math.min(a[1], y), Math.max(a[2], x), Math.max(a[3], y)], [1e9, 1e9, -1e9, -1e9]); return [(b[0] + b[2]) / 2, (b[1] + b[3]) / 2]; };

/** The drawing itself, in metres: draw, select, move and reshape. */
export default function Canvas({ v, image, mpp, show, graph, editable, snapOn, tool, draft, setDraft, finish, sel, setSel, change }: Props) {
  const svg = useRef<SVGSVGElement>(null);
  const drag = useRef<{ index: number; from: P; base: Venue } | null>(null);
  const [live, setLive] = useState<Venue | null>(null); // while dragging
  const [cursor, setCursor] = useState<P | null>(null);
  const shown = live ?? v, picture = show.blueprint && image ? { w: image.w * mpp, h: image.h * mpp } : NO_PICTURE;
  const W = Math.max(shown.widthM, picture.w), H = Math.max(shown.heightM, picture.h), pad = Math.max(W, H) * 0.04;
  const unit = Math.max(W, H) / 900; // about one screen pixel in metres

  /** A pointer position in metres, snapped. skip: a corner that must not snap to itself. */
  const where = (e: { clientX: number; clientY: number }, skip?: P): P => {
    const m = svg.current!.getScreenCTM()!.inverse(), q = new DOMPoint(e.clientX, e.clientY).matrixTransform(m);
    const shapes = [...v.zones, ...v.obstacles].map((o) => o.polygonM as P[]).map((s) => (skip ? s.filter((x) => dist(x, skip) > 0.01) : s)).filter((s) => s.length);
    const p = snap([q.x, q.y], shapes, 9 * unit, snapOn && tool !== "calibrate");
    return [Math.max(0, Math.min(W, p[0])), Math.max(0, Math.min(H, p[1]))];
  };
  const addPoint = (p: P) => {
    const done = draft.length >= 3, again = draft.length > 0 && dist(p, draft[draft.length - 1]) < 0.05;
    if (done && (again || dist(p, draft[0]) < 9 * unit)) { finish(draft); return; }
    if (again) return;
    const next = [...draft, p];
    if (LINES.includes(tool) && next.length === 2) finish(next);
    else setDraft(next);
  };
  const click = (e: PE) => {
    if (e.button || !editable) return;
    if (tool === "select") setSel(null);
    else addPoint(where(e));
  };
  const grab = (e: PE, index: number) => {
    if (!sel || !editable) return;
    e.stopPropagation();
    (e.target as Element).setPointerCapture(e.pointerId);
    drag.current = { index, from: where(e), base: v };
  };
  const moveTo = (e: PE) => {
    const d = drag.current;
    if (!d || !sel) { if (tool !== "select") setCursor(where(e)); return; }
    const p = where(e, d.index >= 0 ? pointsOf(find(d.base, sel)!)[d.index] : undefined);
    setLive(reshape(d.base, sel, (q) => (d.index >= 0 ? q.map((x, i) => (i === d.index ? p : x)) : q.map((x): P => [x[0] + p[0] - d.from[0], x[1] + p[1] - d.from[1]]))));
  };
  const drop = () => { if (live) change(live); setLive(null); drag.current = null; };
  const pick: Pick = (kind, id) => ({
    onPointerDown: (e) => { if (tool !== "select") return; e.stopPropagation(); if (sel?.id === id) grab(e, -1); else setSel({ kind, id }); },
    className: sel?.id === id ? "sel" : "",
  });

  return (
    <svg ref={svg} className={`canvas ${tool === "select" ? "" : "placing"}`} viewBox={`${-pad} ${-pad} ${W + 2 * pad} ${H + 2 * pad}`} onPointerDown={click} onPointerMove={moveTo} onPointerUp={drop} role="application" aria-label={`Drawing of ${v.name}`}>
      <rect x={0} y={0} width={shown.widthM} height={shown.heightM} className="sheet" />
      {picture.w > 0 && v.blueprintUrl && <image href={v.blueprintUrl} width={picture.w} height={picture.h} opacity={0.3} preserveAspectRatio="none" />}
      {show.zones && <Zones v={shown} unit={unit} pick={pick} />}
      {graph && <GraphLines graph={graph} unit={unit} />}
      {show.obstacles && <Obstacles v={shown} unit={unit} pick={pick} />}
      {show.doors && <Doors v={shown} unit={unit} pick={pick} />}
      {editable && sel && <Handles v={v} shown={shown} sel={sel} unit={unit} grab={grab} change={change} />}
      <DraftLine draft={draft} cursor={cursor} drawing={tool !== "select"} unit={unit} />
    </svg>
  );
}

function DraftLine({ draft, cursor, drawing, unit }: { draft: P[]; cursor: P | null; drawing: boolean; unit: number }) {
  return <>
    {draft.length > 0 && <polyline points={pts(cursor ? [...draft, cursor] : draft)} className="draft" strokeWidth={2 * unit} />}
    {drawing && cursor && <circle cx={cursor[0]} cy={cursor[1]} r={4 * unit} className="cursor" />}
  </>;
}

interface LayerProps { v: Venue; unit: number; pick: Pick }

const Zones = ({ v, unit, pick }: LayerProps) => v.zones.map((z) => {
  const [x, y] = mid(z.polygonM as P[]);
  return <g key={z.id} {...pick("zones", z.id)}><polygon points={pts(z.polygonM as P[])} className={`zone ${z.type}`} strokeWidth={1.6 * unit} /><text x={x} y={y} fontSize={12 * unit}>{z.name}</text></g>;
});

const Obstacles = ({ v, unit, pick }: LayerProps) => v.obstacles.map((o) => (
  <g key={o.id} {...pick("obstacles", o.id)}>{o.polygonM.length === 2 ? <polyline points={pts(o.polygonM as P[])} className="wall" strokeWidth={Math.max(o.thicknessM, 3.5 * unit)} /> : <polygon points={pts(o.polygonM as P[])} className="block" strokeWidth={unit} />}</g>));

function Doors({ v, unit, pick }: LayerProps) {
  const doors = [...v.exits.map((e) => ["exits", e] as const), ...v.entrances.map((e) => ["entrances", e] as const)];
  return doors.map(([k, e]) => {
    const [x, y] = mid(e.segmentM as P[]);
    return <g key={e.id} {...pick(k, e.id)}><polyline points={pts(e.segmentM as P[])} className={k === "exits" ? "exit" : "gate"} strokeWidth={7 * unit} />
      <text x={Math.max(45 * unit, Math.min(v.widthM - 45 * unit, x))} y={y + (y > v.heightM / 2 ? -11 : 18) * unit} fontSize={11 * unit}>{e.name}</text></g>;
  });
}

function GraphLines({ graph, unit }: { graph: Graph; unit: number }) {
  const pos = Object.fromEntries(graph.nodes.map((n) => [n.id, n.pos]));
  return <>
    {graph.edges.map((e, i) => <line key={i} x1={pos[e.a][0]} y1={pos[e.a][1]} x2={pos[e.b][0]} y2={pos[e.b][1]} className="edge" strokeWidth={unit} />)}
    {graph.nodes.map((n) => <circle key={n.id} cx={n.pos[0]} cy={n.pos[1]} r={4 * unit} className={`node ${n.kind}`} />)}
  </>;
}

/** Square handles move a corner. Round ones, between two corners, add one. */
function Handles({ v, shown, sel, unit, grab, change }: { v: Venue; shown: Venue; sel: Sel; unit: number; grab: (e: PE, i: number) => void; change: (v: Venue) => void }) {
  const o = find(shown, sel);
  if (!o) return null;
  const corners = pointsOf(o), closed = "polygonM" in o && corners.length > 2;
  return <>
    {corners.map((p, i) => <rect key={i} x={p[0] - 5 * unit} y={p[1] - 5 * unit} width={10 * unit} height={10 * unit} className="handle" strokeWidth={1.5 * unit} onPointerDown={(e) => grab(e, i)} />)}
    {closed && corners.map((p, i) => { const q = corners[(i + 1) % corners.length], m: P = [(p[0] + q[0]) / 2, (p[1] + q[1]) / 2]; return <circle key={`m${i}`} cx={m[0]} cy={m[1]} r={4 * unit} className="add" strokeWidth={unit} onPointerDown={(e) => { e.stopPropagation(); change(reshape(v, sel, (s) => [...s.slice(0, i + 1), m, ...s.slice(i + 1)])); }}><title>Add a corner</title></circle>; })}
  </>;
}
