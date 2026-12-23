import { create } from "zustand";
import { emptyLive, parseFrame, reduce, type Frame, type LiveState, type Message } from "./live/model";
import type { Venue } from "./types";

export type Role = "viewer" | "operator" | "supervisor";
export type Screen = "editor" | "audit" | "entry" | "live" | "sandbox" | "video" | "compare" | "replay" | "settings";
export type Palette = "standard" | "safe";
export interface Layers { blueprint: boolean; heat: boolean; people: boolean; zones: boolean; routes: boolean; hazards: boolean; staff: boolean }
type Link = "idle" | "connecting" | "open" | "lost";

interface State {
  user: { name: string; role: Role } | null;
  notice: string;
  screen: Screen;
  palette: Palette;
  layers: Layers;
  venueId: string;
  runId: string;
  venue: Venue | null; // the venue the open run uses
  live: LiveState;
  link: Link;
  heardAt: number; // wall time of the last message of any kind
  zone: string | null;
  horizon: number; // seconds ahead that the map shows; 0 is now
  toast: { text: string; bad: boolean } | null;
  set: (p: Partial<State>) => void;
  say: (text: string, bad?: boolean) => void;
  openRun: (id: string, venue: Venue) => void;
  closeRun: () => void;
}

const SCREENS: Screen[] = ["editor", "audit", "entry", "live", "sandbox", "video", "compare", "replay", "settings"];
const fromHash = (): Screen => (SCREENS.includes(location.hash.slice(2) as Screen) ? (location.hash.slice(2) as Screen) : "live");
const saved = <T,>(k: string, d: T): T => {
  try { return JSON.parse(localStorage.getItem(k) ?? "null") ?? d; } catch { return d; }
};

/** Positions arrive 10 times a second, so they bypass React and go straight to the canvas. */
export const frames = { current: null as Frame | null, listeners: new Set<() => void>() };
export const pushFrame = (f: Frame | null) => { frames.current = f; frames.listeners.forEach((l) => l()); };

let socket: WebSocket | null = null;
let retry = 0;
let toastTimer = 0;

export const useStore = create<State>((set, get) => ({
  user: null, notice: "", screen: fromHash(), palette: saved("palette", "standard"), venueId: saved("venueId", "demo-ground"),
  layers: { blueprint: false, heat: true, people: true, zones: true, routes: true, hazards: true, staff: false },
  runId: "", venue: null, live: emptyLive(), link: "idle", heardAt: 0, zone: null, horizon: 0, toast: null,
  set: (p) => {
    set(p);
    if (p.screen) location.hash = `/${p.screen}`;
    if (p.palette) localStorage.setItem("palette", JSON.stringify(p.palette));
    if (p.venueId) localStorage.setItem("venueId", JSON.stringify(p.venueId));
  },
  say: (text, bad = false) => {
    clearTimeout(toastTimer);
    set({ toast: { text, bad } });
    toastTimer = window.setTimeout(() => set({ toast: null }), bad ? 8000 : 4000);
  },
  openRun: (id, venue) => {
    get().closeRun();
    set({ runId: id, venue, live: emptyLive(), zone: null, horizon: 0 });
    sessionStorage.setItem("runId", id);
    connect(id);
  },
  closeRun: () => {
    clearTimeout(retry);
    const s = socket;
    socket = null;
    s?.close();
    pushFrame(null);
    sessionStorage.removeItem("runId");
    set({ runId: "", venue: null, live: emptyLive(), link: "idle", zone: null });
  },
}));

window.addEventListener("hashchange", () => useStore.setState({ screen: fromHash() }));

function connect(id: string) {
  const { setState, getState } = useStore;
  setState({ link: getState().link === "lost" ? "lost" : "connecting" });
  const seq = getState().live.seq;
  const ws = new WebSocket(`${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/ws/v1/runs/${id}?lastSeq=${seq}`);
  ws.binaryType = "arraybuffer";
  socket = ws;
  ws.onmessage = (e) => {
    if (socket !== ws) return;
    if (typeof e.data !== "string") {
      const f = parseFrame(e.data);
      if (f) pushFrame(f);
      setState({ heardAt: Date.now() });
      return;
    }
    const m: Message = JSON.parse(e.data);
    setState((s) => ({ live: reduce(s.live, m), link: "open", heardAt: Date.now() }));
  };
  ws.onclose = (e) => {
    if (socket !== ws) return;
    if (e.code === 4409) {
      useStore.getState().closeRun();
      useStore.getState().say("That run is no longer active. You can open it in Replay.", true);
      return;
    }
    setState({ link: "lost" });
    retry = window.setTimeout(() => connect(id), 1000);
  };
}
