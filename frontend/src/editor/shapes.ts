// Changes to the shapes of a venue. Everything here returns a new venue and touches nothing else.
import type { Entrance, Exit, Obstacle, Venue, Zone } from "../types";
import { area, dist, newId, type P } from "./geometry";

export type Kind = "zones" | "exits" | "entrances" | "obstacles";
export interface Sel { kind: Kind; id: string }
export type Shape = Zone | Exit | Entrance | Obstacle;
export const KINDS: Kind[] = ["zones", "exits", "entrances", "obstacles"];
export const TOOLS = [
  ["select", "Select and edit"], ["calibrate", "Set scale"], ["walkable", "Zone"], ["corridor", "Corridor"], ["stairs", "Stairs"], ["assembly", "Assembly point"],
  ["assistance", "Assistance point"], ["stage", "Stage"], ["restricted", "Closed area"], ["wall", "Wall"], ["barrier", "Barrier"], ["obstacle", "Obstacle"], ["exit", "Exit"], ["entrance", "Entrance"],
] as const;
export type Tool = (typeof TOOLS)[number][0];
/** Drawn with two clicks. */
export const LINES: Tool[] = ["calibrate", "wall", "barrier", "exit", "entrance"];

export const pointsOf = (o: Shape): P[] => ("polygonM" in o ? o.polygonM : o.segmentM) as P[];
const movedTo = <T extends Shape>(o: T, p: P[]): T => ({ ...o, ["polygonM" in o ? "polygonM" : "segmentM"]: p });
const list = (v: Venue, kind: Kind) => v[kind] as Shape[];

export const find = (v: Venue, s: Sel | null): Shape | null => (s && list(v, s.kind).find((o) => o.id === s.id)) ?? null;
const update = (v: Venue, s: Sel, f: (o: Shape) => Shape): Venue => ({ ...v, [s.kind]: list(v, s.kind).map((o) => (o.id === s.id ? f(o) : o)) });
export const edit = (v: Venue, s: Sel, p: object): Venue => update(v, s, (o) => ({ ...o, ...p }));
export const reshape = (v: Venue, s: Sel, f: (p: P[]) => P[]): Venue => update(v, s, (o) => movedTo(o, f(pointsOf(o))));
export const remove = (v: Venue, s: Sel): Venue => ({ ...v, [s.kind]: list(v, s.kind).filter((o) => o.id !== s.id) });

/** A copy 2 m further along both axes. */
export function duplicate(v: Venue, s: Sel): [Venue, Sel] {
  const o = find(v, s)!, id = newId(v, s.kind.slice(0, -1));
  const copy = { ...movedTo(o, pointsOf(o).map((p): P => [p[0] + 2, p[1] + 2])), id, name: `${o.name || o.id} copy` };
  return [{ ...v, [s.kind]: [...list(v, s.kind), copy] }, { kind: s.kind, id }];
}

function newZone(v: Venue, id: string, type: Zone["type"], points: P[]): Zone {
  const size = area(points), letter = String.fromCharCode(65 + (v.zones.filter((z) => z.type === "walkable").length % 26));
  return {
    id, venueId: v.id, name: type === "walkable" ? `Zone ${letter}` : TOOLS.find((t) => t[0] === type)![1], polygonM: points, type, areaM2: size,
    capacity: type === "stage" || type === "restricted" ? 0 : Math.round(size * 2), densityProfile: "moving", stepFree: type !== "stairs", slopePct: 0,
  };
}

/** The venue with a newly drawn shape, and which one it is. */
export function draw(v: Venue, tool: Exclude<Tool, "select" | "calibrate">, points: P[]): [Venue, Sel] {
  const add = (kind: Kind, o: Shape): [Venue, Sel] => [{ ...v, [kind]: [...list(v, kind), o] }, { kind, id: o.id }];
  const seg = points.slice(0, 2) as [P, P];
  switch (tool) {
    case "exit": return add("exits", {
      id: newId(v, "exit"), venueId: v.id, name: `Exit ${v.exits.length + 1}`, segmentM: seg, widthM: Math.round(dist(seg[0], seg[1]) * 10) / 10, flowRatePerMPerMin: 60,
      conditionFactor: 1, capacityPerMin: 0, capacityOverridePerMin: null, overrideReason: "", status: "open", stepFree: true,
    });
    case "entrance": return add("entrances", { id: newId(v, "gate"), name: `Gate ${v.entrances.length + 1}`, segmentM: seg, ratePerMin: 120 });
    case "wall":
    case "barrier":
    case "obstacle": return add("obstacles", { id: newId(v, tool), name: `${tool[0].toUpperCase()}${tool.slice(1)} ${v.obstacles.length + 1}`, kind: tool, polygonM: points, thicknessM: 0.3 });
    default: return add("zones", newZone(v, newId(v, "zone"), tool, points));
  }
}
