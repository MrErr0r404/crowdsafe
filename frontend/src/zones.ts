import type { Venue } from "./types";

/** A point in metres. */
export type P = [number, number];

/** The zones people can be in. */
export const openZones = (v: Venue | null) => (v ? v.zones.filter((z) => z.type !== "stage" && z.type !== "restricted") : []);

export function inside([x, y]: P, poly: P[]) {
  let hit = false;
  for (let i = 0, j = poly.length - 1; i < poly.length; j = i++) {
    const [xi, yi] = poly[i], [xj, yj] = poly[j];
    if (yi > y !== yj > y && x < ((xj - xi) * (y - yi)) / (yj - yi) + xi) hit = !hit;
  }
  return hit;
}
/** The middle of a shape, or a point near its first corner when the middle lies outside it. */
export const centre = (poly: P[]): P => {
  const b = poly.reduce((a, [x, y]) => [Math.min(a[0], x), Math.min(a[1], y), Math.max(a[2], x), Math.max(a[3], y)], [1e9, 1e9, -1e9, -1e9]);
  const c: P = [(b[0] + b[2]) / 2, (b[1] + b[3]) / 2];
  return inside(c, poly) ? c : [poly[0][0] * 0.7 + c[0] * 0.3, poly[0][1] * 0.7 + c[1] * 0.3];
};
