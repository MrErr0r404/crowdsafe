import type { Venue } from "../types";

export type P = [number, number];
export const dist = (a: P, b: P) => Math.hypot(a[0] - b[0], a[1] - b[1]);
export const area = (p: P[]) => Math.abs(p.reduce((s, [x, y], i) => { const [a, b] = p[(i + 1) % p.length]; return s + x * b - a * y; }, 0) / 2);
const r2 = (x: number) => Math.round(x * 100) / 100;

/** Metres per pixel from two clicked points and their real distance. Mirrors the server rule. */
export function scaleFrom(a: P, b: P, metresPerPixelNow: number, realM: number): number {
  const px = dist(a, b) / metresPerPixelNow;
  if (px < 1 || !(realM > 0)) throw new Error("Choose two separate points and enter a distance above zero.");
  return realM / px;
}

/** Shapes were drawn over the image, so a new scale moves them with it. */
export function rescale(v: Venue, mpp: number, image?: { w: number; h: number }): Venue {
  const f = mpp / (v.metresPerPixel ?? PROVISIONAL);
  const s = (p: P): P => [r2(p[0] * f), r2(p[1] * f)];
  const seg = (q: [P, P]): [P, P] => [s(q[0]), s(q[1])];
  return {
    ...v, metresPerPixel: mpp, widthM: r2(image ? image.w * mpp : v.widthM * f), heightM: r2(image ? image.h * mpp : v.heightM * f),
    zones: v.zones.map((z) => ({ ...z, polygonM: (z.polygonM as P[]).map(s) })),
    obstacles: v.obstacles.map((o) => ({ ...o, polygonM: (o.polygonM as P[]).map(s) })),
    exits: v.exits.map((e) => ({ ...e, segmentM: seg(e.segmentM as [P, P]), widthM: r2(e.widthM * f) })),
    entrances: v.entrances.map((e) => ({ ...e, segmentM: seg(e.segmentM as [P, P]) })),
  };
}
export const PROVISIONAL = 0.1; // metres per pixel shown before calibration

/** Snap to a nearby corner, then a nearby edge, then the 0.5 m grid. */
export function snap(p: P, shapes: P[][], reach: number, on: boolean): P {
  if (!on) return [r2(p[0]), r2(p[1])];
  let best: P | null = null, d = reach;
  for (const s of shapes) for (const q of s) if (dist(p, q) < d) { d = dist(p, q); best = q; }
  if (best) return [best[0], best[1]];
  for (const s of shapes) for (let i = 0; i < s.length; i++) {
    const a = s[i], b = s[(i + 1) % s.length], l = dist(a, b) ** 2;
    if (!l) continue;
    const t = Math.max(0, Math.min(1, ((p[0] - a[0]) * (b[0] - a[0]) + (p[1] - a[1]) * (b[1] - a[1])) / l));
    const q: P = [a[0] + t * (b[0] - a[0]), a[1] + t * (b[1] - a[1])];
    // Keep to the grid along straight edges.
    const g: P = [a[1] === b[1] ? Math.round(q[0] * 2) / 2 : q[0], a[0] === b[0] ? Math.round(q[1] * 2) / 2 : q[1]];
    if (dist(p, q) < d) { d = dist(p, q); best = g; }
  }
  return best ? [r2(best[0]), r2(best[1])] : [Math.round(p[0] * 2) / 2, Math.round(p[1] * 2) / 2];
}

export interface History<T> { past: T[]; now: T; future: T[] }
export const start = <T,>(now: T): History<T> => ({ past: [], now, future: [] });
export const commit = <T,>(h: History<T>, now: T): History<T> => ({ past: [...h.past, h.now].slice(-100), now, future: [] });
export const undo = <T,>(h: History<T>): History<T> =>
  h.past.length ? { past: h.past.slice(0, -1), now: h.past[h.past.length - 1], future: [h.now, ...h.future] } : h;
export const redo = <T,>(h: History<T>): History<T> =>
  h.future.length ? { past: [...h.past, h.now], now: h.future[0], future: h.future.slice(1) } : h;

export function newId(v: Venue, prefix: string) {
  const ids = new Set([...v.zones, ...v.exits, ...v.entrances, ...v.obstacles].map((o) => o.id));
  let n = 1;
  while (ids.has(`${prefix}_${n}`)) n++;
  return `${prefix}_${n}`;
}
