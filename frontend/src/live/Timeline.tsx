import { clock, type TimelineItem } from "./model";

const MARK = { incident: "◆", alert: "▲", decision: "■" };
const NAME = { incident: "Incidents", alert: "Alerts", decision: "Decisions" };

/** Three lanes over run time. With onSeek it is also the replay scrubber. */
export default function Timeline({ items, now, end, onSeek }: { items: TimelineItem[]; now: number; end: number; onSeek?: (ms: number) => void }) {
  const span = Math.max(end, 60000);
  return (
    <div className="timeline" aria-label="Timeline">
      {(["incident", "alert", "decision"] as const).map((k) => (
        <div key={k} className="lane"><span>{NAME[k]}</span><div>{items.filter((i) => i.kind === k).map((i, n) => (
          <button key={n} className={`mark ${k}`} style={{ left: `${Math.min(100, (i.ms / span) * 100)}%` }} title={`${clock(i.ms)} ${i.text}`}
            aria-label={`${clock(i.ms)} ${i.text}`} disabled={!onSeek} onClick={() => onSeek?.(i.ms)}>{MARK[k]}</button>))}
          <i style={{ left: `${Math.min(100, (now / span) * 100)}%` }} /></div></div>))}
      {onSeek ? <input type="range" min={0} max={end} step={1000} value={now} onChange={(e) => onSeek(Number(e.target.value))} aria-label="Replay position" aria-valuetext={clock(now)} />
        : <p className="last">{items.length ? `${clock(items[items.length - 1].ms)} ${items[items.length - 1].text}` : "Nothing has happened yet."}</p>}
    </div>
  );
}
