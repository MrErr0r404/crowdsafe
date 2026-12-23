"""Run report as JSON and PDF. Everything in it comes from stored data."""
from __future__ import annotations

import io
from xml.sax.saxutils import escape

from reportlab.graphics.charts.lineplots import LinePlot
from reportlab.graphics.shapes import Drawing, String
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from engine.risk.levels import LEVEL_NAMES

NOTICE = ("Decision support only. Not a certified life-safety system. Follow the approved venue safety plan and "
          "emergency services.")
LIMITS = [
    "The simulation does not calculate physical crush forces.",
    "Density thresholds, score weights and replan limits are engineering defaults, not certified limits.",
    "Compliance, group share, reaction delay and walking speeds are assumptions that need local calibration.",
    "Announcements were logged for review only. Nothing was sent.",
]

COUNT_LIMITS = [
    "The numbers are counts made or supplied by people. CrowdSafe did not check them.",
    "Without a densest-spot value, only the average density of a zone is known. A crush in one spot can be hidden.",
    LIMITS[1],
]


def build(run, events, audit, series) -> dict:
    latest: dict[str, dict] = {}
    alerts: dict[str, dict] = {}
    incidents: dict[str, dict] = {}
    for e in events:
        if e.type in ("plan_proposed", "plan_active"):
            latest[e.payload["id"]] = e.payload
        elif e.type == "alert":
            alerts[e.payload["id"]] = e.payload
        elif e.type == "incident":
            incidents[e.payload["id"]] = e.payload
    return dict(notice=NOTICE, run=run.doc, venue=dict(id=run.venue_doc["id"], name=run.venue_doc["name"]),
                names={o["id"]: o["name"] for k in ("zones", "exits") for o in run.venue_doc[k]},
                scenario={k: run.scenario_doc.get(k) for k in ("id", "name", "crowdSize", "compliance", "urgency",
                                                          "reducedMobilityShare", "reactionMedianSec", "groupShare")},
                metrics=run.metrics, complete=run.metrics is not None, incidents=list(incidents.values()),
                alerts=list(alerts.values()), plans=list(latest.values()), auditLog=[a.doc for a in audit], series=series,
                limitations=LIMITS if run.doc.get("source", "simulation") == "simulation" else COUNT_LIMITS)


def clock(ms) -> str:
    s = int(ms // 1000)
    return f"{s // 60}:{s % 60:02d}"


def pdf(r: dict) -> bytes:
    css = getSampleStyleSheet()
    body, h1, h2 = css["BodyText"], css["Title"], css["Heading2"]
    small = css["BodyText"].clone("small", fontSize=7.5, leading=9.5)

    def p(text, style=small):
        return Paragraph(escape(str(text)), style)

    def table(head, rows, widths):
        t = Table([[p(h) for h in head]] + [[p(c) for c in row] for row in rows], colWidths=[w * mm for w in widths], repeatRows=1)
        t.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#e6eaf0")),
                               ("GRID", (0, 0), (-1, -1), 0.3, colors.HexColor("#b8c0cc")), ("VALIGN", (0, 0), (-1, -1), "TOP")]))
        return t

    counted = r["run"].get("source", "simulation") != "simulation"
    names, run, m = r["names"], r["run"], r["metrics"] or {}
    out = [p(f"CrowdSafe run report: {r['venue']['name']}", h1), p(r["notice"], css["Heading4"]),
           p((f"Real counts: {r['scenario']['name']}. " if counted else
              f"Scenario: {r['scenario']['name']} with {r['scenario']['crowdSize']} people. Strategy: {run['strategy']}. Seed {run['seed']}. ") +
             f"Engine {run['engineVersion']}, thresholds version {run['thresholdVersion']}. "
             f"Run {run['id']}, created {run['createdAt'][:19]} UTC. Status: {run['status']}.", body)]
    if run.get("autoApprove"):
        out.append(p("Demo mode: plans were approved automatically, not by a person.", css["Heading4"]))
    if counted:
        out.append(p("This run watched counts. It has no evacuation results.", body))
    elif not r["complete"]:
        out.append(p("This run has not finished, so final results are not available.", body))
    else:
        def sec(k):
            return "Not reached" if m.get(k) is None else f"{m[k]:.0f} s ({m[k] / 60:.1f} min)"
        out += [p("Results", h2), table(["Measure", "Value"], [
            ["People evacuated", f"{m['evacuated']} of {m['total']}"], ["Not evacuated at the end", m["notEvacuated"]],
            ["Total evacuation time", sec("evacuationTimeSec")], ["Time for 95% to leave", sec("t95Sec")],
            ["Reduced-mobility clearance", sec("reducedMobilityClearanceSec")],
            ["Peak local density", f"{m['peakLocalDensity']:.1f} people/m²"],
            ["Time spent at high-risk density", f"{m['personSecRed']:.0f} person-seconds"],
            ["Time spent in critical density", f"{m['personSecCritical']:.0f} person-seconds"],
            ["Incident to active plan", sec("replanDelaySec")],
            ["Exit use", ", ".join(f"{names.get(e, e)}: {n}" for e, n in m["exitUse"].items())]], [60, 115])]
    if len(r["series"]) > 2:
        d = Drawing(175 * mm, 62 * mm)
        for i, (key, title, colour) in enumerate((("remaining", "People counted" if counted else "People remaining", "#1f5fae"), ("peak", "Highest local density (people/m²)", "#b3471d"))):
            c = LinePlot()
            c.x, c.y, c.width, c.height = (8 + i * 90) * mm, 10 * mm, 74 * mm, 40 * mm
            c.data = [[(s["t"] / 60, s[key]) for s in r["series"]]]
            c.lines[0].strokeColor, c.lines[0].strokeWidth = colors.HexColor(colour), 1.2
            c.yValueAxis.valueMin = 0
            c.xValueAxis.labels.fontSize = c.yValueAxis.labels.fontSize = 6
            d.add(c)
            d.add(String((8 + i * 90) * mm, 54 * mm, f"{title}, by minute", fontSize=8))
        out += [Spacer(1, 4 * mm), d]
    out += [p("Incidents", h2), table(["Start", "End", "Type", "Target"], [
        [clock(i["startMs"]), clock(i["endMs"]) if i["endMs"] is not None else "", i["type"].replace("_", " "),
         names.get(i["targetId"], i["targetId"])] for i in r["incidents"]] or [["", "", "None", ""]], [20, 20, 55, 80])]
    out += [p("Plans and decisions", h2)]
    for pl in r["plans"]:
        head = f"{pl['id']} at {clock(pl['createdMs'])}: {pl['status']}" + (f" by {pl['decidedBy']}" if pl["decidedBy"] else "")
        out += [p(head, css["Heading4"]), p(pl["action"]), p(f"Why: {pl['rationale']}")]
        if pl["kind"] == "evacuation":
            out.append(p(f"{pl['expectedEffect']} Confidence: {pl['confidenceLabel']}."))
        if pl["decisionReason"]:
            out.append(p(f"Decision reason: {pl['decisionReason']}"))
        if pl["violations"]:
            out.append(p("Safety problems: " + " ".join(pl["violations"])))
    out += [p("Alerts", h2), table(["Time", "Level", "Alert", "Reasons", "Status"], [
        [clock(a["openedMs"]), LEVEL_NAMES[a["level"]], a["title"], " ".join(x["text"] for x in a["reasons"]), a["status"]]
        for a in r["alerts"]] or [["", "", "None", "", ""]], [14, 16, 50, 75, 20])]
    out += [PageBreak(), p("Audit log", h2), table(["Run time", "Wall time (UTC)", "User", "Action", "Object", "Reason"], [
        [clock(a["simTimeMs"]), a["wallTime"][:19], a["userId"], a["action"].replace("_", " "), a["objectId"], a["reason"]]
        for a in r["auditLog"]], [16, 32, 27, 40, 22, 38])]
    out += [p("Limitations", h2)] + [p(f"• {x}", body) for x in r["limitations"]]

    def footer(canvas, doc):
        canvas.setFont("Helvetica", 7)
        canvas.drawString(15 * mm, 8 * mm, NOTICE)
        canvas.drawRightString(195 * mm, 8 * mm, f"Page {doc.page}")
    buf = io.BytesIO()
    SimpleDocTemplate(buf, pagesize=A4, leftMargin=15 * mm, rightMargin=15 * mm, topMargin=14 * mm, bottomMargin=16 * mm,
                      title=f"CrowdSafe report {run['id']}", author="CrowdSafe").build(out, onFirstPage=footer, onLaterPages=footer)
    return buf.getvalue()
