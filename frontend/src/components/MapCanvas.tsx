import { useEffect, useRef } from "react";
import { COLORS, LEVEL_TEXT, type Level } from "./ui";
import type { Frame } from "../live/model";
import { useStore, type Layers } from "../store";
import type { Assignment, ExitState, Incident, LevelBands, Obstacle, StaffTask, Venue } from "../types";

export type P = [number, number];
export interface View { scale: number; x: number; y: number }
export interface MapProps {
  venue: Venue;
  layers: Layers;
  frame?: () => Frame | null;
  subscribe?: (cb: () => void) => () => void;
  levels?: Record<string, Level>;
  counts?: Record<string, number>;
  shade?: Record<string, Level>; // one colour per zone, when nothing finer is known
  details?: Record<string, string>; // replaces the head count under a zone name
  scale?: LevelBands; // where the heatmap colours begin
  hotspots?: Record<string, P | null>;
  exits?: ExitState[];
  incidents?: Incident[];
  obstacles?: Obstacle[] | null;
  routes?: Assignment[];
  oldRoutes?: Assignment[];
  staff?: StaffTask[];
  corridor?: P[];
  selected?: string | null;
  onZone?: (id: string | null) => void;
  onPoint?: (p: P) => void; // set while the operator is placing something
  overlay?: (ctx: CanvasRenderingContext2D, toScreen: (p: P) => P, view: View) => void;
  label: string;
}

export function inside([x, y]: P, poly: P[]) {
  let hit = false;
  for (let i = 0, j = poly.length - 1; i < poly.length; j = i++) {
    const [xi, yi] = poly[i], [xj, yj] = poly[j];
    if (yi > y !== yj > y && x < ((xj - xi) * (y - yi)) / (yj - yi) + xi) hit = !hit;
  }
  return hit;
}
export const centre = (poly: P[]): P => {
  const b = poly.reduce((a, [x, y]) => [Math.min(a[0], x), Math.min(a[1], y), Math.max(a[2], x), Math.max(a[3], y)], [1e9, 1e9, -1e9, -1e9]);
  const c: P = [(b[0] + b[2]) / 2, (b[1] + b[3]) / 2];
  return inside(c, poly) ? c : [poly[0][0] * 0.7 + c[0] * 0.3, poly[0][1] * 0.7 + c[1] * 0.3];
};
const shortName = (n: string) => n.replace(/\s*\(.*\)/, "");
const hex = (h: string) => [1, 3, 5].map((i) => parseInt(h.slice(i, i + 2), 16));

const images = new Map<string, HTMLImageElement>();
function blueprint(url: string, ready: () => void) {
  let img = images.get(url);
  if (!img) {
    img = new Image();
    img.src = url;
    images.set(url, img);
  }
  if (!img.complete) img.addEventListener("load", ready, { once: true });
  return img;
}

export default function MapCanvas(props: MapProps) {
  const ref = useRef<HTMLCanvasElement>(null);
  const latest = useRef(props);
  latest.current = props;
  const palette = useStore((s) => s.palette);
  const view = useRef<View | null>(null);
  const dirty = useRef<() => void>(() => {});
  const zoom = useRef<(factor: number) => void>(() => {});

  useEffect(() => {
    const canvas = ref.current!;
    const ctx = canvas.getContext("2d")!;
    const heat = document.createElement("canvas");
    let raf = 0;
    const colors = COLORS[palette];
    const draw = () => {
      raf = 0;
      const p = latest.current, { venue: v, layers } = p;
      const dpr = devicePixelRatio || 1, w = canvas.clientWidth, h = canvas.clientHeight;
      if (!w || !h) return;
      if (canvas.width !== Math.round(w * dpr) || canvas.height !== Math.round(h * dpr)) {
        canvas.width = Math.round(w * dpr);
        canvas.height = Math.round(h * dpr);
      }
      if (!view.current) {
        const s = Math.min((w - 48) / v.widthM, (h - 40) / v.heightM);
        view.current = { scale: s, x: (w - v.widthM * s) / 2, y: (h - v.heightM * s) / 2 };
      }
      const { scale: k, x: ox, y: oy } = view.current;
      const at = ([x, y]: P): P => [ox + x * k, oy + y * k];
      const path = (pts: P[], close = true) => {
        ctx.beginPath();
        pts.forEach((q, i) => (i ? ctx.lineTo(...at(q)) : ctx.moveTo(...at(q))));
        if (close) ctx.closePath();
      };
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      ctx.clearRect(0, 0, w, h);
      ctx.lineJoin = "round";
      ctx.lineCap = "butt";
      if (layers.blueprint && v.blueprintUrl) {
        const img = blueprint(v.blueprintUrl, () => dirty.current());
        if (img.complete && img.naturalWidth) {
          ctx.globalAlpha = 0.35;
          const m = v.metresPerPixel;
          ctx.drawImage(img, ...at([0, 0]), (m ? img.naturalWidth * m : v.widthM) * k, (m ? img.naturalHeight * m : v.heightM) * k);
          ctx.globalAlpha = 1;
        }
      }
      for (const z of v.zones) {
        path(z.polygonM as P[]);
        ctx.fillStyle = z.type === "stage" ? "#3a444d" : z.type === "restricted" ? "#1b2228" : "#1c252c";
        if (!layers.blueprint || z.type === "stage") ctx.fill();
        ctx.strokeStyle = "#3d4a54";
        ctx.lineWidth = 1;
        ctx.stroke();
      }
      if (layers.heat && p.shade) for (const z of v.zones) {
        const lv = p.shade[z.id];
        if (!lv || lv === "unknown") continue;
        path(z.polygonM as P[]);
        ctx.globalAlpha = lv === "green" ? 0.12 : 0.42;
        ctx.fillStyle = colors[lv];
        ctx.fill();
        ctx.globalAlpha = 1;
      }
      const f = p.frame?.();
      if (f && layers.heat) {
        // Highest local density per 1 m cell, blurred by scaling.
        const W = Math.ceil(v.widthM), H = Math.ceil(v.heightM);
        heat.width = W;
        heat.height = H;
        const hc = heat.getContext("2d")!, img = hc.createImageData(W, H);
        const stops: [number, number[]][] = [[p.scale?.yellow ?? 2, hex(colors.yellow)], [p.scale?.red ?? 4, hex(colors.red)], [p.scale?.critical ?? 5, hex(colors.critical)]];
        for (let i = 0; i < f.n; i++) {
          const c = (Math.min(H - 1, (f.xy[i * 2 + 1] / 100) | 0) * W + Math.min(W - 1, (f.xy[i * 2] / 100) | 0)) * 4;
          const d = f.rho[i] / 10;
          if (d < stops[0][0]) continue;
          const rgb = d >= stops[2][0] ? stops[2][1] : d >= stops[1][0] ? stops[1][1] : stops[0][1];
          const a = Math.min(225, 40 + d * 38);
          if (a > img.data[c + 3]) img.data.set([...rgb, a], c);
        }
        hc.putImageData(img, 0, 0);
        ctx.imageSmoothingEnabled = true;
        ctx.drawImage(heat, ...at([0, 0]), W * k, H * k);
      }
      if (p.corridor && p.corridor.length > 1) strip(p.corridor);
      for (const i of p.incidents ?? []) if (i.active && i.responderPathM.length > 1) strip(i.responderPathM as P[]);
      if (f && layers.people) {
        const r = Math.max(1.2, Math.min(k * 0.42, 5));
        ctx.fillStyle = "rgba(226,236,243,.82)";
        for (let i = 0; i < f.n; i++) ctx.fillRect(ox + (f.xy[i * 2] / 100) * k - r / 2, oy + (f.xy[i * 2 + 1] / 100) * k - r / 2, r, r);
      }
      for (const o of p.obstacles ?? v.obstacles) {
        path(o.polygonM as P[], o.polygonM.length > 2);
        ctx.strokeStyle = ctx.fillStyle = "#8b98a5";
        ctx.lineWidth = Math.max(2, o.thicknessM * k);
        if (o.polygonM.length > 2) ctx.fill();
        else ctx.stroke();
      }
      if (layers.hazards) for (const i of p.incidents ?? []) {
        if (!i.active || i.polygonM.length < 3) continue;
        path(i.polygonM as P[]);
        ctx.save();
        ctx.clip();
        ctx.strokeStyle = "#ffffff";
        ctx.lineWidth = 2;
        const [cx, cy] = at(centre(i.polygonM as P[])), R = 60 * k;
        ctx.beginPath();
        for (let d = -R; d < R; d += 9) { ctx.moveTo(cx + d - R, cy + R); ctx.lineTo(cx + d + R, cy - R); }
        ctx.stroke();
        ctx.restore();
        path(i.polygonM as P[]);
        ctx.stroke();
        tag(i.type === "fire" ? "Fire" : "Medical", cx, cy, "#fff", "#12181d");
      }
      if (layers.routes) {
        for (const a of p.oldRoutes ?? []) route(a, 0.3, "#b9c6cf", [4, 6]);
        for (const a of p.routes ?? []) if (a.share >= 0.1) route(a, 0.95, "#ffffff");
      }
      for (const z of v.zones) {
        if (z.type === "restricted") continue;
        const lv = p.levels?.[z.id];
        if (layers.zones && lv) {
          // Stroke inside the outline, so neighbours never hide each other's level.
          ctx.save();
          path(z.polygonM as P[]);
          ctx.clip();
          ctx.strokeStyle = colors[lv];
          ctx.lineWidth = lv === "green" ? 2 : lv === "critical" ? 9 : 6;
          ctx.setLineDash(lv === "unknown" ? [6, 5] : []);
          ctx.stroke();
          ctx.restore();
        }
        if (p.selected === z.id) {
          path(z.polygonM as P[]);
          ctx.strokeStyle = "#fff";
          ctx.lineWidth = 2;
          ctx.setLineDash([8, 4]);
          ctx.stroke();
          ctx.setLineDash([]);
        }
        if (layers.zones) {
          const [cx, cy] = at(centre(z.polygonM as P[]));
          const text = shortName(z.name);
          tag(z.type === "stage" ? text : lv ? `${text}: ${LEVEL_TEXT[lv]}` : text, cx, cy, lv && lv !== "green" ? colors[lv] : "#d5dee4", "rgba(13,18,22,.84)",
            p.details?.[z.id] !== undefined ? p.details[z.id] : p.counts?.[z.id] !== undefined && z.type !== "stage" ? `${p.counts[z.id].toLocaleString("en-IN")} people` : "");
        }
      }
      if (layers.zones) for (const [z, q] of Object.entries(p.hotspots ?? {})) {
        const lv = p.levels?.[z];
        if (!q || (lv !== "red" && lv !== "critical")) continue;
        const [x, y] = at(q);
        ctx.strokeStyle = "#fff";
        ctx.lineWidth = 2;
        ctx.beginPath();
        ctx.arc(x, y, Math.max(8, 2 * k), 0, 7);
        ctx.moveTo(x - 14, y); ctx.lineTo(x - 5, y); ctx.moveTo(x + 5, y); ctx.lineTo(x + 14, y);
        ctx.stroke();
      }
      for (const e of v.entrances) door(e.segmentM as [P, P], "#8fb3c9", shortName(e.name), "");
      for (const e of v.exits) {
        const st = p.exits?.find((x) => x.exitId === e.id);
        const status = st?.status ?? e.status, shut = status === "blocked" || status === "unsafe";
        door(e.segmentM as [P, P], shut ? colors.red : "#f2f6f8", shortName(e.name), shut || status !== "open" ? status : st ? `${Math.round(st.flowPerMin)}/min` : "", shut);
      }
      if (layers.staff) for (const s of p.staff ?? []) {
        const [x, y] = at(s.positionM as P);
        ctx.fillStyle = s.status === "suggested" ? "rgba(13,18,22,.9)" : "#f2f6f8";
        ctx.strokeStyle = "#f2f6f8";
        ctx.lineWidth = 2;
        ctx.fillRect(x - 6, y - 6, 12, 12);
        ctx.strokeRect(x - 6, y - 6, 12, 12);
      }
      p.overlay?.(ctx, at, view.current);

      function strip(pts: P[]) {
        path(pts, false);
        ctx.strokeStyle = "rgba(143,179,201,.45)";
        ctx.lineWidth = 3 * k;
        ctx.stroke();
        ctx.setLineDash([10, 8]);
        ctx.strokeStyle = "#cfe3ef";
        ctx.lineWidth = 1.5;
        ctx.stroke();
        ctx.setLineDash([]);
      }
      function route(a: Assignment, alpha: number, color: string, dash: number[] = []) {
        if (a.pathM.length < 2) return;
        const pts = a.pathM as P[];
        ctx.globalAlpha = alpha;
        ctx.setLineDash(dash);
        const width = dash.length ? 2 : 2 + a.share * 4;
        if (!dash.length) { path(pts, false); ctx.strokeStyle = "#0d1216"; ctx.lineWidth = width + 3; ctx.stroke(); }
        path(pts, false);
        ctx.strokeStyle = color;
        ctx.lineWidth = width;
        ctx.stroke();
        ctx.setLineDash([]);
        const [x1, y1] = at(pts[pts.length - 2]), [x2, y2] = at(pts[pts.length - 1]), t = Math.atan2(y2 - y1, x2 - x1), s = 6 + width;
        ctx.fillStyle = color;
        ctx.beginPath();
        ctx.moveTo(x2 + 3 * Math.cos(t), y2 + 3 * Math.sin(t));
        ctx.lineTo(x2 - s * Math.cos(t - 0.5), y2 - s * Math.sin(t - 0.5));
        ctx.lineTo(x2 - s * Math.cos(t + 0.5), y2 - s * Math.sin(t + 0.5));
        ctx.fill();
        ctx.globalAlpha = 1;
      }
      function door(seg: [P, P], color: string, name: string, sub: string, cross = false) {
        const [a, b] = [at(seg[0]), at(seg[1])], m: P = [(a[0] + b[0]) / 2, (a[1] + b[1]) / 2];
        ctx.strokeStyle = color;
        ctx.lineWidth = 6;
        ctx.beginPath();
        ctx.moveTo(...a);
        ctx.lineTo(...b);
        ctx.stroke();
        if (cross) {
          ctx.lineWidth = 3;
          ctx.beginPath();
          ctx.moveTo(m[0] - 7, m[1] - 7); ctx.lineTo(m[0] + 7, m[1] + 7); ctx.moveTo(m[0] + 7, m[1] - 7); ctx.lineTo(m[0] - 7, m[1] + 7);
          ctx.stroke();
        }
        ctx.font = "600 11px 'Segoe UI', system-ui, sans-serif";
        const half = (Math.max(ctx.measureText(name).width, ctx.measureText(sub).width) + 10) / 2;
        const x = Math.max(half + 2, Math.min(w - half - 2, m[0])), y = m[1] < h / 2 && m[1] < oy + 30 ? m[1] + 24 : m[1] > oy + v.heightM * k - 30 ? m[1] - 24 : m[1] - Math.abs(b[1] - a[1]) / 2 - 20;
        tag(name, x, y, cross ? color : "#f2f6f8", "rgba(13,18,22,.9)", sub);
      }
      function tag(text: string, x: number, y: number, color: string, bg: string, sub = "") {
        ctx.font = "600 12px 'Segoe UI', system-ui, sans-serif";
        ctx.textAlign = "center";
        ctx.textBaseline = "middle";
        const tw = Math.max(ctx.measureText(text).width, ctx.measureText(sub).width) + 10, th = sub ? 31 : 18;
        x = Math.max(tw / 2 + 2, Math.min(w - tw / 2 - 2, x));
        y = Math.max(th / 2 + 2, Math.min(h - th / 2 - 2, y));
        ctx.fillStyle = bg;
        ctx.fillRect(x - tw / 2, y - th / 2, tw, th);
        ctx.fillStyle = color;
        ctx.fillText(text, x, sub ? y - 7 : y);
        if (sub) {
          ctx.font = "11px 'Segoe UI', system-ui, sans-serif";
          ctx.fillStyle = "#c3ced6";
          ctx.fillText(sub, x, y + 8);
        }
      }
    };
    const ask = () => { raf ||= requestAnimationFrame(draw); };
    dirty.current = ask;
    const size = new ResizeObserver(() => { if (!moved) view.current = null; ask(); });
    size.observe(canvas);
    const off = latest.current.subscribe?.(ask);

    let drag: { x: number; y: number; vx: number; vy: number } | null = null, moved = false, click = false;
    const metres = (e: MouseEvent): P => {
      const r = canvas.getBoundingClientRect(), q = view.current!;
      return [(e.clientX - r.left - q.x) / q.scale, (e.clientY - r.top - q.y) / q.scale];
    };
    const down = (e: PointerEvent) => {
      if (!view.current || e.button > 1) return;
      drag = { x: e.clientX, y: e.clientY, vx: view.current.x, vy: view.current.y };
      click = e.button === 0;
      canvas.setPointerCapture(e.pointerId);
    };
    const move = (e: PointerEvent) => {
      if (!drag || Math.hypot(e.clientX - drag.x, e.clientY - drag.y) < 4) return;
      click = false;
      moved = true;
      view.current = { ...view.current!, x: drag.vx + e.clientX - drag.x, y: drag.vy + e.clientY - drag.y };
      ask();
    };
    const up = (e: PointerEvent) => {
      if (drag && click) {
        const p = latest.current, q = metres(e);
        if (p.onPoint) p.onPoint(q);
        else p.onZone?.(p.venue.zones.find((z) => z.type !== "stage" && z.type !== "restricted" && inside(q, z.polygonM as P[]))?.id ?? null);
      }
      drag = null;
    };
    const wheel = (e: WheelEvent) => {
      e.preventDefault();
      if (!view.current) return;
      const r = canvas.getBoundingClientRect();
      zoomAt(Math.exp(-e.deltaY * 0.0012), e.clientX - r.left, e.clientY - r.top);
    };
    const zoomAt = (by: number, mx: number, my: number) => {
      const q = view.current;
      if (!q) return;
      const s = Math.max(1, Math.min(80, q.scale * by)), f = s / q.scale;
      moved = true;
      view.current = { scale: s, x: mx - (mx - q.x) * f, y: my - (my - q.y) * f };
      ask();
    };
    const fit = () => { moved = false; view.current = null; ask(); };
    zoom.current = (by) => (by ? zoomAt(by, canvas.clientWidth / 2, canvas.clientHeight / 2) : fit());
    canvas.addEventListener("pointerdown", down);
    canvas.addEventListener("pointermove", move);
    canvas.addEventListener("pointerup", up);
    canvas.addEventListener("wheel", wheel, { passive: false });
    canvas.addEventListener("dblclick", fit);
    ask();
    return () => {
      cancelAnimationFrame(raf);
      size.disconnect();
      off?.();
      canvas.removeEventListener("pointerdown", down);
      canvas.removeEventListener("pointermove", move);
      canvas.removeEventListener("pointerup", up);
      canvas.removeEventListener("wheel", wheel);
      canvas.removeEventListener("dblclick", fit);
    };
  }, [palette, props.venue.id, props.subscribe]);

  useEffect(() => dirty.current());
  return <>
    <canvas ref={ref} className={props.onPoint ? "map placing" : "map"} role="img" aria-label={props.label} />
    <div className="zoom" role="group" aria-label="Map zoom">
      <button aria-label="Zoom in" onClick={() => zoom.current(1.5)}>+</button><button aria-label="Zoom out" onClick={() => zoom.current(1 / 1.5)}>−</button><button onClick={() => zoom.current(0)}>Fit</button>
    </div>
  </>;
}
