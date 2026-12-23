import { useEffect, useRef, useState, type ReactNode } from "react";
import { useStore, type Palette } from "../store";

export type Level = "unknown" | "green" | "yellow" | "red" | "critical";
export const COLORS: Record<Palette, Record<Level, string>> = {
  standard: { unknown: "#8b98a5", green: "#4caf7a", yellow: "#e8c14a", red: "#f0685a", critical: "#d58bff" },
  // Okabe-Ito hues: distinct under the common forms of colour blindness.
  safe: { unknown: "#8b98a5", green: "#56b4e9", yellow: "#f0e442", red: "#e8803a", critical: "#f2a7d0" },
};
export const LEVEL_TEXT: Record<Level, string> = { unknown: "Unknown", green: "Normal", yellow: "Watch", red: "High risk", critical: "Critical" };

/** Each level has its own shape, so colour is never the only signal. */
export function LevelIcon({ level, size = 14 }: { level: Level; size?: number }) {
  const c = COLORS[useStore((s) => s.palette)][level];
  const shape = {
    unknown: <circle cx="8" cy="8" r="5.5" fill="none" stroke={c} strokeWidth="2" strokeDasharray="3 2" />,
    green: <circle cx="8" cy="8" r="5" fill={c} />,
    yellow: <path d="M8 2 15 14H1Z" fill={c} />,
    red: <path d="M8 1 15 8 8 15 1 8Z" fill={c} />,
    critical: <path d="M5 1h6l4 4v6l-4 4H5l-4-4V5Z" fill={c} />,
  }[level];
  return (
    <svg width={size} height={size} viewBox="0 0 16 16" aria-hidden="true">
      {shape}
      {level === "critical" && <path d="M8 4v5M8 11v1.6" stroke="#12181d" strokeWidth="2" />}
    </svg>
  );
}
export const LevelTag = ({ level }: { level: Level }) => (
  <span className="level"><LevelIcon level={level} /> {LEVEL_TEXT[level]}</span>
);

const WORD: Record<string, string> = { pass: "Pass", warning: "Warning", fail: "Fail" };
const MARK: Record<string, string> = { pass: "●", warning: "▲", fail: "◆" };
export const Verdict = ({ r }: { r: string }) => <span className={`verdict ${r}`}>{MARK[r]} {WORD[r]}</span>;

export const Loading = ({ what = "Loading" }: { what?: string }) => <div className="state" role="status"><span className="spinner" /> {what}</div>;
export const Empty = ({ title, children }: { title: string; children?: ReactNode }) => (
  <div className="state"><strong>{title}</strong><div>{children}</div></div>
);
export const Failed = ({ error, retry }: { error: string; retry?: () => void }) => (
  <div className="state bad" role="alert"><strong>{error}</strong>{retry && <button onClick={retry}>Try again</button>}</div>
);

/** Loads data for a screen and gives it the loading, error and retry states. */
export function useLoad<T>(load: () => Promise<T>, deps: unknown[]) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState("");
  const [n, again] = useState(0);
  useEffect(() => {
    let live = true;
    setError("");
    load().then((d) => live && setData(d)).catch((e) => live && setError(e.message));
    return () => { live = false; };
  }, [...deps, n]);
  return { data, error, setData, reload: () => again((x) => x + 1) };
}

export function Dialog({ title, onClose, children }: { title: string; onClose: () => void; children: ReactNode }) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => { ref.current?.showModal(); }, []);
  return (
    <dialog ref={ref} onClose={onClose} aria-label={title}>
      <header><h2>{title}</h2><button className="quiet" onClick={() => ref.current?.close()} aria-label="Close">✕</button></header>
      {children}
    </dialog>
  );
}

export const can = (role: string | undefined, need: "operator" | "supervisor") =>
  // The tablet view is read-only by design.
  !matchMedia("(max-width: 1100px)").matches && (role === "supervisor" || (need === "operator" && role === "operator"));
