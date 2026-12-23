import { useState, type KeyboardEvent, type RefObject } from "react";
import { SERIES } from "../components/chart";
import type { Pt } from "./model";

const mid = (p: Pt, q: Pt): Pt => [(p[0] + q[0]) / 2, (p[1] + q[1]) / 2];
const STEP: Record<string, Pt> = { ArrowLeft: [-0.01, 0], ArrowRight: [0.01, 0], ArrowUp: [0, -0.01], ArrowDown: [0, 0.01] };

interface Props {
  video: RefObject<HTMLVideoElement | null>;
  file: { file: File; url: string };
  size: Pt | null; // in pixels, once known
  areas: Pt[][]; // corners as shares of the picture
  people: Pt[] | null; // null: not counted yet, so the sides are named instead
  onSize: (s: Pt) => void;
  onBad: () => void;
  onTime: (t: number) => void;
  onArea: (corners: Pt[]) => void;
  marking: Pt[] | null;
  setMarking: (m: Pt[] | null) => void;
}

/** The video with the marked areas and counted people drawn over it. Areas are marked with the mouse or the keyboard. */
export default function Picture({ video, file, size, onSize, onBad, onTime, ...drawing }: Props) {
  return (
    <div className="videobox">
      <video ref={video} src={file.url} controls muted playsInline aria-label={file.file.name} onError={onBad}
        onLoadedMetadata={(e) => { const v = e.currentTarget; if (v.videoWidth) onSize([v.videoWidth, v.videoHeight]); else onBad(); }} onTimeUpdate={(e) => onTime(e.currentTarget.currentTime)} />
      {size && <Overlay key={drawing.marking ? "marking" : "shown"} size={size} {...drawing} />}
    </div>
  );
}

type Drawing = Pick<Props, "areas" | "people" | "onArea" | "marking" | "setMarking"> & { size: Pt };

function Overlay({ size: [w, h], areas, people, marking, setMarking, onArea }: Drawing) {
  const [cursor, setCursor] = useState<Pt | null>(null); // for marking with the keyboard
  const unit = Math.max(w, h) / 100, line = (c: Pt[]) => c.map(([x, y]) => `${x * w},${y * h}`).join(" ");
  const place = (p: Pt) => {
    if (!marking) return;
    const corners = [...marking, p];
    if (corners.length < 4) setMarking(corners);
    else onArea(corners);
  };
  const keys = (e: KeyboardEvent) => {
    const by = STEP[e.key], at = cursor ?? [0.5, 0.5] as Pt;
    if (by) setCursor(at.map((v, i) => Math.min(1, Math.max(0, v + by[i] * (e.shiftKey ? 5 : 1)))) as Pt);
    else if (e.key === "Enter") place(at);
    else if (e.key === "Escape") setMarking(null);
    else return;
    e.preventDefault();
  };
  const role = marking ? { className: "marking", tabIndex: 0, role: "application", onKeyDown: keys, "aria-label": "Mark four corners. Click, or use the arrow keys and Enter." }
    : { className: "", tabIndex: -1, role: "img", "aria-label": "Marked areas and counted people" };
  return (
    <svg viewBox={`0 0 ${w} ${h}`} {...role} onClick={(e) => { const r = e.currentTarget.getBoundingClientRect(); place([(e.clientX - r.left) / r.width, (e.clientY - r.top) / r.height]); }}>
      {areas.map((c, i) => <g key={i}><polygon points={line(c)} fill="none" stroke={SERIES[i % 4]} strokeWidth={unit * 0.4} />{!people && ["A", "B"].map((s, k) => { const [x, y] = mid(c[k], c[k + 1]); return <text key={s} x={x * w} y={y * h} fontSize={unit * 3}>{s}</text>; })}</g>)}
      {marking && <><polyline points={line(marking)} fill="none" stroke="#ffd9a6" strokeWidth={unit * 0.4} />{marking.map((p, i) => <circle key={i} cx={p[0] * w} cy={p[1] * h} r={unit * 0.7} fill="#ffd9a6" />)}{cursor && <circle cx={cursor[0] * w} cy={cursor[1] * h} r={unit} fill="none" stroke="#fff" strokeWidth={unit * 0.3} />}</>}
      {people?.map(([x, y], i) => <circle key={i} cx={x * w} cy={y * h} r={unit * 0.6} fill="#fff" stroke="#10161a" strokeWidth={unit * 0.2} />)}
    </svg>
  );
}
