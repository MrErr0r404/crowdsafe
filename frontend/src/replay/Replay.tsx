import { useState } from "react";
import { get } from "../api";
import { Empty, Failed, Loading, useLoad } from "../components/ui";
import { duration, isCounted, strategyName } from "../live/model";
import type { Metrics, Run } from "../types";
import Player from "./Player";

interface Row { run: Run; scenarioName: string; venueName: string; metrics: Metrics | null; note: string }

export default function Replay() {
  const [id, setId] = useState("");
  const runs = useLoad(() => get<Row[]>("/runs"), [id]);
  if (id) return <Player key={id} id={id} back={() => setId("")} />;
  if (runs.error) return <Failed error={runs.error} retry={runs.reload} />;
  if (!runs.data) return <Loading what="Loading runs" />;
  const rows = runs.data.filter((r) => r.run.status !== "created");
  return (
    <div className="page"><h1>Replay and report</h1>
      {!rows.length && <Empty title="No runs to replay yet.">Start a run in Live operations. It appears here as soon as it begins.</Empty>}
      {rows.length > 0 && <table><thead><tr><th>Scenario</th><th>Started</th><th>Strategy</th><th>Seed</th><th>Status</th><th>Evacuated</th><th>Time</th><th /></tr></thead><tbody>{rows.map((r) => (
        <tr key={r.run.id}><td>{r.scenarioName}<br /><span className="dim">{r.venueName}</span></td><td>{new Date(r.run.createdAt).toLocaleString()}</td><td>{strategyName(r.run)}</td><td className="num">{!isCounted(r.run) && r.run.seed}</td><td>{r.run.status}{r.note && <><br /><span className="dim">{r.note}</span></>}</td>
          <td className="num">{r.metrics ? `${r.metrics.evacuated} of ${r.metrics.total}` : ""}</td><td className="num">{r.metrics ? duration(r.metrics.evacuationTimeSec) : ""}</td><td><button onClick={() => setId(r.run.id)}>Open replay</button></td></tr>))}</tbody></table>}
    </div>
  );
}
