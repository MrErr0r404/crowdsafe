import { useEffect, useMemo, useRef, useState } from "react";
import { get } from "../api";
import { decodeBase64, parsePositions, type Analytics, type Frame } from "../live/model";
import type { Incident } from "../types";

export interface Stored { frame: Frame; analytics: Analytics; incidents: Incident[] }
const CHUNK = 60;

/** The recorded second at t, loading a minute at a time and a little ahead. */
export default function useFrames(id: string, t: number) {
  const store = useRef(new Map<number, Stored>());
  const asked = useRef(new Set<number>());
  const listeners = useRef(new Set<() => void>());
  const shown = useRef<Frame | null>(null); // stays on screen while the next one loads
  const [, loaded] = useState(0);
  const [last, setLast] = useState(0);
  const [error, setError] = useState("");
  const fetchAt = (ms: number) => {
    const from = Math.floor(ms / 1000 / CHUNK) * CHUNK * 1000;
    if (asked.current.has(from)) return;
    asked.current.add(from);
    get<{ frames: any[]; lastMs: number }>(`/runs/${id}/frames?fromMs=${from}&limit=${CHUNK}`).then((r) => {
      for (const f of r.frames) store.current.set(f.simTimeMs, { frame: parsePositions(decodeBase64(f.positions), 0, f.simTimeMs)!, analytics: f.analytics, incidents: f.incidents });
      setLast(r.lastMs);
      loaded((x) => x + 1);
    }).catch((e) => { asked.current.delete(from); setError(e.message); });
  };
  useEffect(() => { fetchAt(t); if (t + 20000 < last) fetchAt(t + 20000); }, [t, last]);
  useEffect(() => { listeners.current.forEach((l) => l()); });
  const current = store.current.get(t);
  if (current) shown.current = current.frame;
  const map = useMemo(() => ({
    frame: () => shown.current,
    subscribe: (cb: () => void) => { listeners.current.add(cb); return () => { listeners.current.delete(cb); }; },
  }), []);
  return { current, last, error, map, has: (ms: number) => store.current.has(ms), retry: () => { setError(""); fetchAt(t); } };
}
