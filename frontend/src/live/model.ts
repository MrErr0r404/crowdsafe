// Pure state for one run, shared by the live view and replay. No React in here, so it is easy to test.
import type {
  Alert, Announcement, CrowdState, EvacuationPlan, Incident, LevelBands, Obstacle, RiskEvent, Run, StaffTask, ZoneForecast,
} from "../types";

export interface LiveMetrics {
  remaining: number; exited: number; total: number; outsideQueue: number; peakDensity: number; personSecRed: number;
  reducedMobilityRemaining: number; clearanceSec: number | null; egressStartSec: number | null; redZones: number;
}
export interface Analytics {
  state: CrowdState; risk: RiskEvent[]; phase: "event" | "egress"; metrics: LiveMetrics; release: Record<string, number>;
  announcements?: Announcement[]; staff?: StaffTask[];
  bands?: Record<string, LevelBands>; scale?: Record<"moving" | "standing", LevelBands>; // missing in recordings made before they existed
}
export interface TimelineItem { ms: number; kind: "incident" | "alert" | "decision"; text: string; level?: string }
export interface HistoryPoint { t: number; remaining: number; zones: Record<string, number> }
export interface LiveState {
  run: Run | null; status: Run["status"]; speed: number; simTimeMs: number; seq: number; analytics: Analytics | null;
  forecasts: Record<string, ZoneForecast>; alerts: Record<string, Alert>; incidents: Record<string, Incident>;
  plans: Record<string, EvacuationPlan>; announcements: Announcement[]; staff: StaffTask[]; corridorM: [number, number][];
  obstacles: Obstacle[] | null; history: HistoryPoint[]; timeline: TimelineItem[]; previousPlanId: string | null;
}
export interface Message { type: string; seq: number; simTimeMs: number; payload: any }

export const emptyLive = (): LiveState => ({
  run: null, status: "created", speed: 1, simTimeMs: 0, seq: 0, analytics: null, forecasts: {}, alerts: {}, incidents: {},
  plans: {}, announcements: [], staff: [], corridorM: [], obstacles: null, history: [], timeline: [], previousPlanId: null,
});

const byId = <T extends { id: string }>(xs: T[]) => Object.fromEntries(xs.map((x) => [x.id, x]));
const INCIDENTS: Record<string, string> = {
  exit_blocked: "Exit blocked", exit_restricted: "Exit partly blocked", exit_open: "Exit opened", fire: "Fire or smoke",
  stage_surge: "Stage surge", medical: "Medical emergency", barrier_failure: "Barrier failure",
  severe_weather: "Severe weather", egress_start: "Evacuation started",
};
export const incidentName = (t: string) => INCIDENTS[t] ?? t;

function note(s: LiveState, item: TimelineItem): TimelineItem[] {
  return s.timeline.some((x) => x.text === item.text && x.ms === item.ms) ? s.timeline : [...s.timeline, item].slice(-400);
}

function incidentItem(p: Incident): TimelineItem {
  const started = p.active || p.endMs === p.startMs;
  return { ms: started ? p.startMs : p.endMs!, kind: "incident", text: incidentName(p.type) + (started ? "" : " cleared") };
}

/** Only the first time a zone gets to high risk: repeats would hide everything else on the timeline. */
const isNews = (p: Alert, ms: number) => p.status === "open" && p.count === 1 && (p.level === "red" || p.level === "critical") && p.openedMs === ms;

export function timelineFrom(type: string, p: any, ms: number): TimelineItem | null {
  if (type === "incident") return Array.isArray(p) ? null : incidentItem(p);
  if (type === "alert") return isNews(p, ms) ? { ms, kind: "alert", text: p.title, level: p.level } : null;
  const told = type === "plan_proposed" ? ["proposed", "rejected"] : type === "plan_active" ? ["active"] : [];
  return told.includes(p.status) ? { ms, kind: "decision", text: `Plan ${p.id} ${p.status}` } : null;
}

function fromSnapshot(s: LiveState, n: LiveState, m: Message): LiveState {
  const p = m.payload, plans = p.plans as EvacuationPlan[];
  const same = s.run?.id === p.run.id && m.simTimeMs >= s.simTimeMs ? s : emptyLive();
  const items = [
    ...(p.incidents as Incident[]).map(incidentItem),
    ...plans.filter((x) => x.activatedMs !== null).map((x): TimelineItem => ({ ms: x.activatedMs!, kind: "decision", text: `Plan ${x.id} active` })),
    ...((p.missed ?? []) as Message[]).map((x) => timelineFrom(x.type, x.payload, x.simTimeMs)).filter((x) => x !== null),
  ];
  const done = plans.filter((x) => x.status === "completed" && x.kind === "evacuation");
  return {
    ...n, run: p.run, status: p.status, speed: p.speed, analytics: p.analytics, seq: m.seq, history: same.history,
    timeline: items.reduce((timeline, x) => note({ ...n, timeline }, x), same.timeline),
    forecasts: Object.fromEntries((p.forecasts as ZoneForecast[]).map((f) => [f.zoneId, f])), alerts: byId(p.alerts),
    incidents: byId(p.incidents), plans: byId(plans), announcements: p.announcements, staff: p.staff, corridorM: p.corridorM,
    obstacles: p.obstacles, previousPlanId: done.at(-1)?.id ?? null,
  };
}

function withAnalytics(n: LiveState, a: Analytics, ms: number): LiveState {
  const point = { t: ms / 1000, remaining: a.metrics.remaining, zones: Object.fromEntries(a.state.zones.map((z) => [z.zoneId, z.densityLocal])) };
  return {
    ...n, analytics: a, announcements: a.announcements ?? n.announcements, staff: a.staff ?? n.staff,
    history: [...n.history.filter((h) => h.t < point.t), point].slice(-300),
  };
}

function withPlan(n: LiveState, p: EvacuationPlan): LiveState {
  const plans = { ...n.plans };
  // A newer proposal replaces older ones, exactly as the server does.
  if (p.status === "proposed") for (const o of Object.values(plans)) if (o.kind === p.kind && o.status === "proposed" && o.id !== p.id) plans[o.id] = { ...o, status: "expired" };
  plans[p.id] = p;
  return { ...n, plans, previousPlanId: p.kind === "evacuation" && p.status === "completed" ? p.id : n.previousPlanId };
}

function withStatus(n: LiveState, p: { status: Run["status"]; speed: number }, m: Message): LiveState {
  const isReset = m.type === "run_status" && p.status === "created" && m.simTimeMs === 0;
  return isReset ? { ...emptyLive(), run: n.run, seq: m.seq, speed: p.speed, obstacles: n.obstacles } : { ...n, status: p.status, speed: p.speed };
}

export function reduce(s: LiveState, m: Message): LiveState {
  const p = m.payload, item = timelineFrom(m.type, p, m.simTimeMs);
  const n: LiveState = { ...s, seq: Math.max(s.seq, m.seq), simTimeMs: m.simTimeMs, timeline: item ? note(s, item) : s.timeline };
  switch (m.type) {
    case "snapshot": return fromSnapshot(s, n, m);
    case "risk_update": return withAnalytics(n, p, m.simTimeMs);
    case "forecast": return { ...n, forecasts: Object.fromEntries((p as ZoneForecast[]).map((f) => [f.zoneId, f])) };
    case "alert": return { ...n, alerts: { ...s.alerts, [p.id]: p } };
    case "incident": return { ...n, incidents: Array.isArray(p) ? byId(p) : { ...s.incidents, [p.id]: p } };
    case "plan_proposed":
    case "plan_active": return withPlan(n, p);
    case "run_status":
    case "heartbeat": return withStatus(n, p, m);
  }
  return n;
}

const ORDER: Record<string, number> = { critical: 3, red: 2, yellow: 1, green: 0, unknown: 1 };
export function sortedAlerts(s: LiveState): Alert[] {
  return Object.values(s.alerts).filter((a) => a.status !== "resolved").sort((a, b) =>
    Number(b.escalated) - Number(a.escalated) || Number(b.status === "open") - Number(a.status === "open") ||
    ORDER[b.level] - ORDER[a.level] || b.openedMs - a.openedMs);
}
export const alertHistory = (s: LiveState): Alert[] =>
  Object.values(s.alerts).filter((a) => a.status === "resolved").sort((a, b) => (b.resolvedMs ?? b.lastMs) - (a.resolvedMs ?? a.lastMs));

/** True for a run that shows people's counts instead of the simulation. Older runs have no source. */
export const isCounted = (r: Run | null) => (r?.source ?? "simulation") !== "simulation";

export const strategyName = (r: Run) => (isCounted(r) ? "Real counts" : r.strategy === "baseline" ? "Baseline" : "With guidance");

export const HORIZONS = [0, 30, 60, 120];
export interface Outlook {
  zoneId: string; timeToRed: number | null; cause: string | null; confidence: number;
  steps: { sec: number; level: Alert["level"]; density: number }[]; // empty: no data to forecast from
}
export const levelOf = (d: number, b: LevelBands) => (d >= b.critical ? "critical" : d >= b.red ? "red" : d >= b.yellow ? "yellow" : "green");
/** Each zone's level from density alone. */
export const densityLevels = (a: Analytics) => Object.fromEntries(a.state.zones.map((z) => {
  const b = a.bands?.[z.zoneId];
  return [z.zoneId, !b || a.risk.find((r) => r.zoneId === z.zoneId)?.level === "unknown" ? "unknown" : levelOf(z.densityLocal, b)] as const;
}));
/** For runs with real counts: an uncounted zone must never read as empty. */
export const countLabels = (a: Analytics) => Object.fromEntries(a.state.zones.map((z) => [z.zoneId, z.notMeasured.includes("count") ? "not counted yet" : `${z.count.toLocaleString("en-IN")} people, ${z.densityLocal.toFixed(1)}/m²`]));
/** The higher of the two methods, as in the risk score: for safety a warning too many is better than one too few. */
export const predicted = (h: ZoneForecast["horizons"][number]) => Math.max(h.trend, h.flowBalance);

/** Forecasts stop at 8 people/m², so a value there means "8 or more". */
export const perM2 = (d: number) => (d >= 8 ? "8+" : d.toFixed(1));

export function outlook(s: LiveState): Outlook[] {
  const a = s.analytics;
  if (!a) return [];
  const rows = a.state.zones.map((z): Outlook => {
    const f = s.forecasts[z.zoneId], b = a.bands?.[z.zoneId];
    if (!f || !b || a.risk.find((r) => r.zoneId === z.zoneId)?.level === "unknown") return { zoneId: z.zoneId, timeToRed: null, cause: null, confidence: 0, steps: [] };
    return {
      zoneId: z.zoneId, timeToRed: f.timeToRedSec, cause: f.mainCause, confidence: f.confidence,
      steps: [{ sec: 0, level: levelOf(z.densityLocal, b), density: z.densityLocal }, ...f.horizons.map((h) => ({ sec: h.horizonSec, level: h.level, density: predicted(h) }))],
    };
  });
  const peak = (o: Outlook) => Math.max(0, ...o.steps.map((x) => x.density));
  return rows.sort((x, y) => (x.timeToRed ?? 1e9) - (y.timeToRed ?? 1e9) || peak(y) - peak(x));
}
const CAUSES: Record<string, string> = {
  EXIT_BLOCKED: "An exit is blocked", DENSITY_RISING: "Density has been rising", INFLOW_EXCEEDS_OUTFLOW: "More people enter than leave",
};
export const causeText = (c: string) => CAUSES[c] ?? c;

export const planWith = (s: LiveState, status: string, kind = "evacuation") =>
  Object.values(s.plans).filter((p) => p.status === status && p.kind === kind).sort((a, b) => b.version - a.version)[0] ?? null;

export interface Frame { simTimeMs: number; n: number; xy: Uint16Array; rho: Uint8Array }

/** Live message: "CSF1", seq, simTimeMs, then the positions block. */
export function parseFrame(buf: ArrayBuffer): Frame | null {
  const v = new DataView(buf);
  if (buf.byteLength < 16 || v.getUint32(0, false) !== 0x43534631) return null;
  return parsePositions(buf, 12, v.getUint32(8, true));
}
/** Positions block: n, then x and y in centimetres, then local density times ten. */
export function parsePositions(buf: ArrayBuffer, at: number, simTimeMs: number): Frame | null {
  const n = new DataView(buf).getUint32(at, true);
  if (buf.byteLength < at + 4 + n * 5) return null;
  return { simTimeMs, n, xy: new Uint16Array(buf.slice(at + 4, at + 4 + n * 4)), rho: new Uint8Array(buf, at + 4 + n * 4, n) };
}
export function decodeBase64(b64: string): ArrayBuffer {
  const s = atob(b64);
  const out = new Uint8Array(s.length);
  for (let i = 0; i < s.length; i++) out[i] = s.charCodeAt(i);
  return out.buffer;
}

export const clock = (ms: number) => `${Math.floor(ms / 60000)}:${String(Math.floor((ms % 60000) / 1000)).padStart(2, "0")}`;
export const duration = (sec: number | null | undefined) =>
  sec === null || sec === undefined ? "Not available" : sec < 60 ? `${Math.round(sec)} s` : `${(sec / 60).toFixed(1)} min`;
