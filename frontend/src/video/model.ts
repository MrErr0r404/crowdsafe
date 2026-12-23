import type { Level } from "../components/ui";
import type { VideoArea } from "../types";

/** Across and down the picture, 0 to 1. */
export type Pt = [number, number];
export interface Draft { corners: Pt[]; zoneId: string; a: string; b: string }
export interface Doc { id: string; status: string; name: string; createdAt: string; venueName: string; zoneNames: Record<string, string>; areas: VideoArea[]; done: number; samples: Sample[]; error: string }

const ORDER: Level[] = ["green", "yellow", "unknown", "red", "critical"];
const rank = (l: Level) => ORDER.indexOf(l);

export interface ZoneCount { zoneId: string; count: number | null; density: number | null; level: Level; reasons: string[]; timeToRedSec: number | null }
export interface Sample { t: number; people: [number, number][]; zones: ZoneCount[] }
export interface Change { t: number; zone: ZoneCount; worse: boolean }

/** The last sample at or before a moment. */
export const sampleAt = (s: Sample[], t: number): Sample | undefined => {
  let lo = 0, hi = s.length;
  while (lo < hi) { const m = (lo + hi) >> 1; if (s[m].t <= t) lo = m + 1; else hi = m; }
  return s[lo - 1] ?? s[0];
};

/** Every moment a zone changed level, leaving out a normal start. */
export function changes(samples: Sample[]): Change[] {
  const last: Record<string, Level> = {}, out: Change[] = [];
  for (const s of samples) for (const zone of s.zones) {
    const before = last[zone.zoneId] ?? "green";
    if (zone.level !== before) out.push({ t: s.t, zone, worse: rank(zone.level) > rank(before) });
    last[zone.zoneId] = zone.level;
  }
  return out;
}
