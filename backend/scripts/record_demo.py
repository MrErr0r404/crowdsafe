"""Records the backup demo run that ships in samples/prerecorded. Run: python backend/scripts/record_demo.py

It is a real run of the engine: blocked-exit scenario, seed 42, plans approved automatically and labelled so.
"""
import gzip
import json
import sys
from pathlib import Path
from types import SimpleNamespace as Row

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

from app import report  # noqa: E402
from app.frames import FrameWriter, positions, read_frames  # noqa: E402
from engine import ENGINE_VERSION  # noqa: E402
from engine.config import default_thresholds  # noqa: E402
from engine.models import Run, Scenario, Venue  # noqa: E402
from engine.session import RunSession  # noqa: E402


def main():
    v = Venue(**json.loads((ROOT / "samples/venues/demo-ground.json").read_text("utf-8")))
    c = Scenario(**json.loads((ROOT / "samples/scenarios/blocked-exit.json").read_text("utf-8")))
    run = Run(id="prerecorded-demo", scenarioId=c.id, venueId=v.id, engineVersion=ENGINE_VERSION, autoApprove=True)
    out = ROOT / "samples/prerecorded"
    out.mkdir(exist_ok=True)
    path = out / "run.frames"
    path.unlink(missing_ok=True)
    w = FrameWriter(path)
    s = RunSession(v, c, default_thresholds(), run, auto_delay=10)
    events, audit = [], []

    def collect():
        events.extend(dict(type=t, simTimeMs=s.sim.ms, payload=p) for t, p in s.drain())
        audit.extend(e.model_dump() for e in s.drain_audit())

    def frame():
        active = [i.model_dump() for i in s.sim.incidents if i.active]
        w.write(s.sim.ms, dict(analytics=s.analytics(), incidents=active), positions(*s.sim.frame()))
    while not s.sim.finished():
        s.step()
        if s.sim.tick % 10 == 0:
            frame()
        collect()
    metrics = s.finish()
    s.audit("run_completed", metrics=metrics.model_dump())
    collect()
    if s.sim.tick % 10:
        frame()
    w.close()
    run.status = "completed"
    doc = dict(run=run.model_dump(), venue=v.model_dump(), scenario=c.model_dump(), metrics=metrics.model_dump(),
               events=json.loads(json.dumps(events)), audit=audit)
    (out / "run.json.gz").write_bytes(gzip.compress(json.dumps(doc).encode(), mtime=0))
    frames, _ = read_frames(path, 0, 2000, 5)
    series = [dict(t=f["simTimeMs"] / 1000, remaining=f["analytics"]["state"]["remaining"],
                   peak=max(z["densityLocal"] for z in f["analytics"]["state"]["zones"])) for f in frames]
    row = Row(doc=doc["run"], venue_doc=doc["venue"], scenario_doc=doc["scenario"], metrics=doc["metrics"])
    data = report.build(row, [Row(type=e["type"], payload=e["payload"]) for e in doc["events"]], [Row(doc=e) for e in audit], series)
    (ROOT / "docs/sample-report.pdf").write_bytes(report.pdf(data))
    print(metrics, *(f"{p.name}: {p.stat().st_size / 1e6:.1f} MB" for p in out.iterdir()), sep="\n")


if __name__ == "__main__":
    main()
