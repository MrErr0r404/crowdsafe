"""Regenerates the sample venues, blueprints and scenario presets. Run: python samples/make_samples.py"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT.parent / "backend"))

from engine.models import Scenario, Venue  # noqa: E402
from engine.venue.validate import refresh_derived  # noqa: E402

STAMP = {"createdAt": "2026-12-20T00:00:00+00:00", "updatedAt": "2026-12-20T00:00:00+00:00"}


def box(x0, y0, x1, y1):
    return [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]


def zone(id, name, b, cap=0, **kw):
    return dict(id=id, name=name, polygonM=box(*b) if isinstance(b, tuple) else b, capacity=cap, **kw)


ground = Venue(
    **STAMP, id="demo-ground", name="Demo Ground", blueprintUrl="/samples/demo-ground.svg", metresPerPixel=0.1,
    widthM=160, heightM=100,
    zones=[
        zone("stage", "Stage", (60, 0, 100, 12), type="stage"),
        zone("backstage_w", "Backstage West", (45, 0, 60, 12), type="restricted"),
        zone("backstage_e", "Backstage East", (100, 0, 115, 12), type="restricted"),
        zone("z_a", "Zone A (Front pit)", (45, 12, 115, 34), 3000, densityProfile="standing"),
        zone("z_b", "Zone B (West field)", (0, 0, 45, 50), 4000, densityProfile="standing"),
        zone("z_c", "Zone C (East field)", (115, 0, 160, 50), 4000, densityProfile="standing"),
        zone("z_d", "Zone D (Centre field)", (45, 34, 115, 62), 4000, densityProfile="standing"),
        zone("z_e", "Zone E (Food court)", [(0, 50), (45, 50), (45, 62), (75, 62), (75, 100), (0, 100)], 5000),
        zone("z_f", "Zone F (South lawn)", [(75, 62), (115, 62), (115, 50), (160, 50), (160, 92), (148, 92),
                                            (148, 100), (75, 100)], 5000),
        zone("assist", "Assistance point", (148, 92, 160, 100), 60, type="assistance"),
    ],
    exits=[
        dict(id="exit_a", name="Exit A (West)", segmentM=((0, 30), (0, 36)), widthM=6),
        dict(id="exit_b", name="Exit B (South-west)", segmentM=((30, 100), (33, 100)), widthM=3),
        dict(id="exit_c", name="Exit C (East)", segmentM=((160, 28), (160, 32)), widthM=4),
        dict(id="exit_d", name="Exit D (South-east)", segmentM=((110, 100), (115, 100)), widthM=5),
    ],
    entrances=[
        dict(id="gate_n", name="Gate North-west", segmentM=((10, 0), (16, 0)), ratePerMin=240),
        dict(id="gate_s", name="Gate South", segmentM=((78, 100), (84, 100)), ratePerMin=240),
    ],
    obstacles=[
        dict(id="foh", name="Sound desk", kind="obstacle", polygonM=box(76, 44, 84, 50)),
        dict(id="bar_w", name="Barrier West", kind="barrier", polygonM=[(45, 12), (45, 26)]),
        dict(id="bar_e", name="Barrier East", kind="barrier", polygonM=[(115, 12), (115, 26)]),
        dict(id="bar_1", name="Pit rail left", kind="barrier", polygonM=[(52, 34), (74, 34)]),
        dict(id="bar_2", name="Pit rail right", kind="barrier", polygonM=[(86, 34), (108, 34)]),
        dict(id="stalls", name="Food stalls", kind="obstacle", polygonM=box(14, 70, 40, 74)),
        dict(id="toilets", name="Toilet block", kind="obstacle", polygonM=box(125, 66, 140, 71)),
    ])

hall = Venue(
    **STAMP, id="small-hall", name="Community Hall", blueprintUrl="/samples/small-hall.svg", metresPerPixel=0.05,
    widthM=40, heightM=24,
    zones=[
        zone("stage", "Stage", (0, 8, 4, 16), type="stage"),
        zone("main", "Main hall", (4, 0, 28, 24), 900, densityProfile="standing"),
        zone("foyer", "Foyer", (28, 4, 36, 20), 250),
        zone("stairs", "Rear stairs", (28, 0, 40, 4), 40, type="stairs", stepFree=False),
        zone("help", "Assistance point", (36, 14, 40, 20), 20, type="assistance"),
    ],
    exits=[
        dict(id="front", name="Front doors", segmentM=((36, 8), (36, 11)), widthM=3),
        dict(id="rear", name="Rear stair door", segmentM=((40, 1), (40, 3)), widthM=2, flowRatePerMPerMin=48,
             stepFree=False),
        dict(id="side", name="Side door", segmentM=((12, 24), (13.5, 24)), widthM=1.5),
    ],
    entrances=[dict(id="door_in", name="Front entry", segmentM=((36, 5), (36, 7)), ratePerMin=60)],
    obstacles=[dict(id="w1", name="Foyer wall north", kind="wall", polygonM=[(28, 4), (28, 9)]),
               dict(id="w2", name="Foyer wall south", kind="wall", polygonM=[(28, 15), (28, 24)]),
               dict(id="w3", name="Stair wall", kind="wall", polygonM=[(28, 4), (40, 4)])])

SPREAD = [dict(zoneId=z, share=s) for z, s in
          (("z_a", .30), ("z_b", .18), ("z_c", .14), ("z_d", .24), ("z_e", .08), ("z_f", .06))]
PRESETS = [
    dict(id="normal-egress", name="Normal egress", crowdSize=3000, urgency=0.0,
         description="End of show at 60% of peak crowd. All exits open.",
         expectedObservations=["Queues form at each exit and drain steadily.",
                               "No exit passes more people than its capacity."]),
    dict(id="peak-egress", name="Peak egress", crowdSize=5000,
         description="Main demo. 5,000 people leave at once. Block Exit A at 30 s by hand, or use 'Blocked exit'.",
         expectedObservations=["Clearance cannot be faster than about 4.6 min with all exits open.",
                               "The largest queues form at the exits nearest the densest zones."]),
    dict(id="arrival-surge", name="Arrival surge", crowdSize=1500, egressStartSec=None, timeLimitSec=1200,
         arrivals=dict(count=3000, durationSec=360,
                       destinations=[dict(zoneId="z_a", share=.7), dict(zoneId="z_d", share=.3)]),
         description="3,000 people arrive in 6 minutes, most heading for the front pit.",
         expectedObservations=["Density in Zone A rises steadily.",
                               "Entry control is recommended if Zone A is forecast to reach high risk."]),
    dict(id="stage-surge", name="Stage surge", crowdSize=5000, egressStartSec=None, timeLimitSec=600,
         events=[dict(timeSec=20, type="stage_surge", targetId="stage",
                      params=dict(share=.5, radiusM=45, durationSec=90))],
         description="Half the people near the stage press forward for 90 s.",
         expectedObservations=["A hotspot forms at the stage front while the zone average stays lower."]),
    dict(id="blocked-exit", name="Blocked exit", crowdSize=5000,
         events=[dict(timeSec=30, type="exit_blocked", targetId="exit_a")],
         description="Peak egress with Exit A blocked 30 s in.",
         expectedObservations=["Without guidance, people reach Exit A before turning back.",
                               "Remaining capacity is 720/min."]),
    dict(id="fire", name="Fire at food court", crowdSize=4000, egressStartSec=45,
         events=[dict(timeSec=20, type="fire", params=dict(x=27, y=80, radiusM=4, growthMPerS=.05))],
         description="A stall fire grows near Exit B; evacuation starts at 45 s.",
         expectedObservations=["Routes avoid the growing hazard area.",
                               "Exit B becomes unsafe if the hazard reaches it."]),
    dict(id="severe-weather", name="Severe weather", crowdSize=4000, egressStartSec=30,
         events=[dict(timeSec=10, type="severe_weather",
                      params=dict(surfaceFactor=.75, zoneIds=["z_b", "z_c", "z_d"]))],
         description="A storm wets open fields; evacuation starts at 30 s.",
         expectedObservations=["Walking speed falls in exposed zones.", "Exposed zones come first in the release order."]),
]


def svg(v: Venue) -> str:
    s = 1 / v.metresPerPixel

    def pts(p):
        return " ".join(f"{x*s:g},{y*s:g}" for x, y in p)

    out = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {v.widthM*s:g} {v.heightM*s:g}" '
           f'width="{v.widthM*s:g}" height="{v.heightM*s:g}"><rect width="100%" height="100%" fill="#f4f1ea"/>']
    for z in v.zones:
        fill = {"stage": "#8a8f98", "restricted": "#c9c4b8"}.get(z.type, "none")
        out.append(f'<polygon points="{pts(z.polygonM)}" fill="{fill}" stroke="#777" stroke-width="3"/>')
    for o in v.obstacles:
        tag = "polyline" if len(o.polygonM) == 2 else "polygon"
        out.append(f'<{tag} points="{pts(o.polygonM)}" fill="#555" stroke="#333" stroke-width="5"/>')
    for e in v.exits:
        out.append(f'<polyline points="{pts(e.segmentM)}" stroke="#1b7f4b" stroke-width="16" fill="none"/>')
    return "".join(out) + "</svg>"


def main():
    from engine.plan.planner import make_fallback
    for v in (ground, hall):
        refresh_derived(v)
        v.fallbackPlan = make_fallback(v, "sample-data", STAMP["createdAt"])
        v.fallbackPlanId = v.fallbackPlan.id
        (ROOT / "venues" / f"{v.id}.json").write_text(v.model_dump_json(indent=1), "utf-8")
        (ROOT / "venues" / f"{v.id}.svg").write_text(svg(v), "utf-8")
    scenarios = [Scenario(**STAMP, venueId="demo-ground", distribution=SPREAD, **p) for p in PRESETS]
    scenarios.append(Scenario(**STAMP, id="hall-egress", venueId="small-hall", name="Hall egress", crowdSize=500,
                              description="Small second venue with a stepped rear exit.",
                              distribution=[dict(zoneId="main", share=.9), dict(zoneId="foyer", share=.1)]))
    for s in scenarios:
        (ROOT / "scenarios" / f"{s.id}.json").write_text(s.model_dump_json(indent=1), "utf-8")


if __name__ == "__main__":
    main()
