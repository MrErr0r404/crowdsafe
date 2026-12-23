import type { Frame } from "../live/model";
import type { Layers } from "../store";
import type { Assignment, ExitState, Incident, LevelBands, Obstacle, StaffTask, Venue, Zone } from "../types";
import { centre, type P } from "../zones";
import { LEVEL_TEXT, type Level } from "./ui";

export interface View { scale: number; x: number; y: number }
/** Everything the map can show. */
export interface Scene {
  venue: Venue;
  layers: Layers;
  frame?: () => Frame | null;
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
  overlay?: (ctx: CanvasRenderingContext2D, toScreen: (p: P) => P, view: View) => void;
}
type Colors = Record<Level, string>;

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

/** Draws in metres on a canvas of w × h pixels. */
class Pen {
  readonly k: number;
  constructor(readonly ctx: CanvasRenderingContext2D, readonly view: View, readonly w: number, readonly h: number, readonly bottom: number) {
    this.k = view.scale;
  }
  at = ([x, y]: P): P => [this.view.x + x * this.k, this.view.y + y * this.k];

  path(pts: P[], close = true) {
    this.ctx.beginPath();
    pts.forEach((q, i) => (i ? this.ctx.lineTo(...this.at(q)) : this.ctx.moveTo(...this.at(q))));
    if (close) this.ctx.closePath();
  }

  tag(text: string, x: number, y: number, color: string, bg: string, sub = "") {
    const { ctx, w, h } = this;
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

  strip(pts: P[]) {
    const { ctx } = this;
    this.path(pts, false);
    ctx.strokeStyle = "rgba(143,179,201,.45)";
    ctx.lineWidth = 3 * this.k;
    ctx.stroke();
    ctx.setLineDash([10, 8]);
    ctx.strokeStyle = "#cfe3ef";
    ctx.lineWidth = 1.5;
    ctx.stroke();
    ctx.setLineDash([]);
  }

  route(a: Assignment, alpha: number, color: string, dash: number[] = []) {
    if (a.pathM.length < 2) return;
    const { ctx } = this, pts = a.pathM as P[];
    ctx.globalAlpha = alpha;
    ctx.setLineDash(dash);
    const width = dash.length ? 2 : 2 + a.share * 4;
    if (!dash.length) { this.path(pts, false); ctx.strokeStyle = "#0d1216"; ctx.lineWidth = width + 3; ctx.stroke(); }
    this.path(pts, false);
    ctx.strokeStyle = color;
    ctx.lineWidth = width;
    ctx.stroke();
    ctx.setLineDash([]);
    const [x1, y1] = this.at(pts[pts.length - 2]), [x2, y2] = this.at(pts[pts.length - 1]), t = Math.atan2(y2 - y1, x2 - x1), s = 6 + width;
    ctx.fillStyle = color;
    ctx.beginPath();
    ctx.moveTo(x2 + 3 * Math.cos(t), y2 + 3 * Math.sin(t));
    ctx.lineTo(x2 - s * Math.cos(t - 0.5), y2 - s * Math.sin(t - 0.5));
    ctx.lineTo(x2 - s * Math.cos(t + 0.5), y2 - s * Math.sin(t + 0.5));
    ctx.fill();
    ctx.globalAlpha = 1;
  }

  /** The name goes beside the door, on the side with more room. */
  private labelY(y: number, height: number) {
    if (y < this.h / 2 && y < this.view.y + 30) return y + 24;
    return y > this.bottom - 30 ? y - 24 : y - height / 2 - 20;
  }

  door(seg: [P, P], color: string, name: string, sub: string, cross = false) {
    const { ctx, w } = this, [a, b] = [this.at(seg[0]), this.at(seg[1])], m: P = [(a[0] + b[0]) / 2, (a[1] + b[1]) / 2];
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
    this.tag(name, Math.max(half + 2, Math.min(w - half - 2, m[0])), this.labelY(m[1], Math.abs(b[1] - a[1])), cross ? color : "#f2f6f8", "rgba(13,18,22,.9)", sub);
  }
}

function drawBlueprint({ ctx, at, k }: Pen, v: Venue, redraw: () => void) {
  const img = blueprint(v.blueprintUrl, redraw), m = v.metresPerPixel;
  if (!img.complete || !img.naturalWidth) return;
  ctx.globalAlpha = 0.35;
  ctx.drawImage(img, ...at([0, 0]), (m ? img.naturalWidth * m : v.widthM) * k, (m ? img.naturalHeight * m : v.heightM) * k);
  ctx.globalAlpha = 1;
}

const FLOOR: Partial<Record<Zone["type"], string>> = { stage: "#3a444d", restricted: "#1b2228" };
function drawFloor(pen: Pen, zones: Zone[], seeThrough: boolean) {
  const { ctx } = pen;
  for (const z of zones) {
    pen.path(z.polygonM as P[]);
    ctx.fillStyle = FLOOR[z.type] ?? "#1c252c";
    if (!seeThrough || z.type === "stage") ctx.fill();
    ctx.strokeStyle = "#3d4a54";
    ctx.lineWidth = 1;
    ctx.stroke();
  }
}

function drawShade(pen: Pen, zones: Zone[], shade: Record<string, Level>, colors: Colors) {
  const { ctx } = pen;
  for (const z of zones) {
    const lv = shade[z.id];
    if (!lv || lv === "unknown") continue;
    pen.path(z.polygonM as P[]);
    ctx.globalAlpha = lv === "green" ? 0.12 : 0.42;
    ctx.fillStyle = colors[lv];
    ctx.fill();
    ctx.globalAlpha = 1;
  }
}

/** Highest local density per 1 m cell, blurred by scaling. */
function drawHeat({ ctx, at, k }: Pen, canvas: HTMLCanvasElement, v: Venue, f: Frame, scale: LevelBands, colors: Colors) {
  const W = Math.ceil(v.widthM), H = Math.ceil(v.heightM);
  canvas.width = W;
  canvas.height = H;
  const hc = canvas.getContext("2d")!, img = hc.createImageData(W, H);
  const [yellow, red, critical] = [hex(colors.yellow), hex(colors.red), hex(colors.critical)];
  for (let i = 0; i < f.n; i++) {
    const c = (Math.min(H - 1, (f.xy[i * 2 + 1] / 100) | 0) * W + Math.min(W - 1, (f.xy[i * 2] / 100) | 0)) * 4;
    const d = f.rho[i] / 10;
    if (d < scale.yellow) continue;
    const rgb = d >= scale.critical ? critical : d >= scale.red ? red : yellow;
    const a = Math.min(225, 40 + d * 38);
    if (a > img.data[c + 3]) img.data.set([...rgb, a], c);
  }
  hc.putImageData(img, 0, 0);
  ctx.imageSmoothingEnabled = true;
  ctx.drawImage(canvas, ...at([0, 0]), W * k, H * k);
}

function drawPeople({ ctx, view, k }: Pen, f: Frame) {
  const r = Math.max(1.2, Math.min(k * 0.42, 5));
  ctx.fillStyle = "rgba(226,236,243,.82)";
  for (let i = 0; i < f.n; i++) ctx.fillRect(view.x + (f.xy[i * 2] / 100) * k - r / 2, view.y + (f.xy[i * 2 + 1] / 100) * k - r / 2, r, r);
}

function drawObstacles(pen: Pen, obstacles: Obstacle[]) {
  const { ctx } = pen;
  for (const o of obstacles) {
    pen.path(o.polygonM as P[], o.polygonM.length > 2);
    ctx.strokeStyle = ctx.fillStyle = "#8b98a5";
    ctx.lineWidth = Math.max(2, o.thicknessM * pen.k);
    if (o.polygonM.length > 2) ctx.fill();
    else ctx.stroke();
  }
}

function drawHazards(pen: Pen, incidents: Incident[]) {
  const { ctx } = pen;
  for (const i of incidents) {
    if (!i.active || i.polygonM.length < 3) continue;
    pen.path(i.polygonM as P[]);
    ctx.save();
    ctx.clip();
    ctx.strokeStyle = "#ffffff";
    ctx.lineWidth = 2;
    const [cx, cy] = pen.at(centre(i.polygonM as P[])), R = 60 * pen.k;
    ctx.beginPath();
    for (let d = -R; d < R; d += 9) { ctx.moveTo(cx + d - R, cy + R); ctx.lineTo(cx + d + R, cy - R); }
    ctx.stroke();
    ctx.restore();
    pen.path(i.polygonM as P[]);
    ctx.stroke();
    pen.tag(i.type === "fire" ? "Fire" : "Medical", cx, cy, "#fff", "#12181d");
  }
}

function drawZoneLevel(pen: Pen, z: Zone, lv: Level, color: string) {
  // Stroke inside the outline, so neighbours never hide each other's level.
  const { ctx } = pen;
  ctx.save();
  pen.path(z.polygonM as P[]);
  ctx.clip();
  ctx.strokeStyle = color;
  ctx.lineWidth = lv === "green" ? 2 : lv === "critical" ? 9 : 6;
  ctx.setLineDash(lv === "unknown" ? [6, 5] : []);
  ctx.stroke();
  ctx.restore();
}

function drawSelection(pen: Pen, z: Zone) {
  const { ctx } = pen;
  pen.path(z.polygonM as P[]);
  ctx.strokeStyle = "#fff";
  ctx.lineWidth = 2;
  ctx.setLineDash([8, 4]);
  ctx.stroke();
  ctx.setLineDash([]);
}

function zoneDetail(z: Zone, s: Scene) {
  const people = s.counts?.[z.id];
  return s.details?.[z.id] ?? (people !== undefined && z.type !== "stage" ? `${people.toLocaleString("en-IN")} people` : "");
}

function drawZoneName(pen: Pen, z: Zone, lv: Level | undefined, s: Scene, colors: Colors) {
  const [cx, cy] = pen.at(centre(z.polygonM as P[])), text = shortName(z.name);
  pen.tag(z.type !== "stage" && lv ? `${text}: ${LEVEL_TEXT[lv]}` : text, cx, cy, lv && lv !== "green" ? colors[lv] : "#d5dee4", "rgba(13,18,22,.84)", zoneDetail(z, s));
}

function drawZones(pen: Pen, s: Scene, colors: Colors) {
  for (const z of s.venue.zones) {
    if (z.type === "restricted") continue;
    const lv = s.levels?.[z.id];
    if (s.layers.zones && lv) drawZoneLevel(pen, z, lv, colors[lv]);
    if (s.selected === z.id) drawSelection(pen, z);
    if (s.layers.zones) drawZoneName(pen, z, lv, s, colors);
  }
}

function drawHotspots({ ctx, at, k }: Pen, spots: Record<string, P | null>, levels: Record<string, Level> = {}) {
  for (const [z, q] of Object.entries(spots)) {
    if (!q || (levels[z] !== "red" && levels[z] !== "critical")) continue;
    const [x, y] = at(q);
    ctx.strokeStyle = "#fff";
    ctx.lineWidth = 2;
    ctx.beginPath();
    ctx.arc(x, y, Math.max(8, 2 * k), 0, 7);
    ctx.moveTo(x - 14, y); ctx.lineTo(x - 5, y); ctx.moveTo(x + 5, y); ctx.lineTo(x + 14, y);
    ctx.stroke();
  }
}

function drawDoors(pen: Pen, v: Venue, states: ExitState[] | undefined, colors: Colors) {
  for (const e of v.entrances) pen.door(e.segmentM as [P, P], "#8fb3c9", shortName(e.name), "");
  for (const e of v.exits) {
    const now = states?.find((x) => x.exitId === e.id), status = now?.status ?? e.status, shut = status === "blocked" || status === "unsafe";
    const flow = now ? `${Math.round(now.flowPerMin)}/min` : "";
    pen.door(e.segmentM as [P, P], shut ? colors.red : "#f2f6f8", shortName(e.name), status === "open" ? flow : status, shut);
  }
}

function drawStaff({ ctx, at }: Pen, staff: StaffTask[]) {
  for (const s of staff) {
    const [x, y] = at(s.positionM as P);
    ctx.fillStyle = s.status === "suggested" ? "rgba(13,18,22,.9)" : "#f2f6f8";
    ctx.strokeStyle = "#f2f6f8";
    ctx.lineWidth = 2;
    ctx.fillRect(x - 6, y - 6, 12, 12);
    ctx.strokeRect(x - 6, y - 6, 12, 12);
  }
}

/** What people are doing on the floor: heatmap, reserved strips and the people themselves. */
function drawCrowd(pen: Pen, s: Scene, heat: HTMLCanvasElement, colors: Colors) {
  const f = s.frame?.();
  if (s.layers.heat && s.shade) drawShade(pen, s.venue.zones, s.shade, colors);
  if (f && s.layers.heat) drawHeat(pen, heat, s.venue, f, s.scale ?? { yellow: 2, red: 4, critical: 5 }, colors);
  if (s.corridor && s.corridor.length > 1) pen.strip(s.corridor);
  for (const i of s.incidents ?? []) if (i.active && i.responderPathM.length > 1) pen.strip(i.responderPathM as P[]);
  if (f && s.layers.people) drawPeople(pen, f);
}

function drawRoutes(pen: Pen, s: Scene) {
  for (const a of s.oldRoutes ?? []) pen.route(a, 0.3, "#b9c6cf", [4, 6]);
  for (const a of s.routes ?? []) if (a.share >= 0.1) pen.route(a, 0.95, "#ffffff");
}

/** heat: a spare canvas for the heatmap. redraw: called when the blueprint has loaded. */
export function drawMap(ctx: CanvasRenderingContext2D, s: Scene, view: View, w: number, h: number, colors: Colors, heat: HTMLCanvasElement, redraw: () => void) {
  const { venue: v, layers } = s, pen = new Pen(ctx, view, w, h, view.y + v.heightM * view.scale);
  ctx.clearRect(0, 0, w, h);
  ctx.lineJoin = "round";
  ctx.lineCap = "butt";
  if (layers.blueprint && v.blueprintUrl) drawBlueprint(pen, v, redraw);
  drawFloor(pen, v.zones, layers.blueprint);
  drawCrowd(pen, s, heat, colors);
  drawObstacles(pen, s.obstacles ?? v.obstacles);
  if (layers.hazards) drawHazards(pen, s.incidents ?? []);
  if (layers.routes) drawRoutes(pen, s);
  drawZones(pen, s, colors);
  if (layers.zones) drawHotspots(pen, s.hotspots ?? {}, s.levels);
  drawDoors(pen, v, s.exits, colors);
  if (layers.staff) drawStaff(pen, s.staff ?? []);
  s.overlay?.(ctx, pen.at, view);
}
