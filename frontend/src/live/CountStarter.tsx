import { useState } from "react";
import { get, post } from "../api";
import { can } from "../components/ui";
import { useStore } from "../store";
import type { Run, Venue } from "../types";

/** Starts a run from real counts: typed in, or read from a CSV file. */
export default function CountStarter() {
  const { venueId, user, openRun, say } = useStore();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const off = busy || !can(user?.role, "operator");
  const start = async (file?: File) => {
    setBusy(true);
    setError("");
    try {
      const run = await post<Run>("/runs/counts", { venueId, csv: file ? await file.text() : null, name: file?.name.slice(0, 120) ?? "" });
      openRun(run.id, await get<Venue>(`/venues/${venueId}`));
    } catch (e: any) { setError(e.message); } finally { setBusy(false); }
  };
  const example = () => get<Venue>(`/venues/${venueId}`).then((v) => {
    const quote = (s: string) => `"${s.replace(/"/g, '""')}"`;
    const zones = v.zones.filter((z) => z.type !== "stage" && z.type !== "restricted");
    // Fills from 1 to 3.4 people/m² in the first zone and stays calm elsewhere.
    const rows = [0, 1, 2, 3, 4].flatMap((m) => zones.map((z, i) => [m * 60, quote(z.name), Math.round(z.areaM2 * (i ? 0.5 : 1 + m * 0.6)), i ? "" : (1.4 + m * 0.7).toFixed(1)].join(",")));
    const url = URL.createObjectURL(new Blob([["time,zone,count,densest_per_m2", ...rows].join("\r\n")], { type: "text/csv" }));
    Object.assign(document.createElement("a"), { href: url, download: "example-counts.csv" }).click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }).catch((e) => say(e.message, true));
  return (
    <section>
      <h2>Or watch real counts</h2>
      <p>The same map, risk levels, forecast and alerts, fed by people counting on site instead of the simulation. No guidance is offered.</p>
      <div className="row">
        <button disabled={off} onClick={() => start()}>Enter counts by hand</button>
        <label>Counts from a CSV file<input type="file" accept=".csv,text/csv" disabled={off} onChange={(e) => { const f = e.target.files?.[0]; e.target.value = ""; if (f) start(f); }} /></label>
        <button className="quiet" onClick={example}>Download an example CSV</button>
      </div>
      {error && <p className="warn" role="alert">{error}</p>}
      <details><summary>CSV format</summary><p>The first line names the columns <code>time,zone,count</code>. Optional columns: <code>densest_per_m2</code>, <code>in_per_min</code> and <code>out_per_min</code>. Time is in seconds, hh:mm or hh:mm:ss. Zone is its name or id in the venue. Use totals only, never names or phone numbers.</p></details>
    </section>
  );
}
