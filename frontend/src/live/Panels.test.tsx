import { beforeEach, describe, expect, it } from "vitest";
import { alert, button, forecast, html, run, signInAs, text, venue } from "../test/sample";
import type { Announcement, StaffTask } from "../types";
import { AlertList, AnnouncementList, StaffBoard } from "./Panels";

beforeEach(() => signInAs("operator"));
const list = (alerts: ReturnType<typeof alert>[], operator = true) => <AlertList live={run({ alerts: Object.fromEntries(alerts.map((a) => [a.id, a])), forecasts: { w: forecast() } })} operator={operator} />;

describe("alert list", () => {
  it("puts the main reason first and says how fast density changes", () => {
    const page = text(list([alert()]));
    expect(page).toContain("Main reason:");
    expect(page.indexOf("Local density is 4.2.")).toBeLessThan(page.indexOf("Density may rise."));
    expect(page).toContain("increasing by 1.5/m² per minute");
    expect(page).toContain("Since 0:45");
  });
  it("marks a forecast as one, with its confidence", () => {
    expect(text(list([alert({ predicted: true, confidence: 0.45, count: 3 })]))).toContain("forecast, 45% confidence, seen 3 times");
  });
  it("lets only an operator acknowledge, and then says who did", () => {
    expect(html(list([alert()]))).not.toContain("disabled");
    expect(html(list([alert()], false))).toContain("disabled");
    const page = text(list([alert({ status: "acknowledged", acknowledgedBy: "ravi" })]));
    expect(page).toContain("Acknowledged by ravi");
  });
  it("keeps finished alerts in the history", () => {
    const page = text(list([alert({ status: "resolved", resolvedMs: 130_000, escalated: true })]));
    expect(page).toContain("No open alerts.");
    expect(page).toContain("Alert history (1)");
    expect(page).toContain("0:45 to 2:10, not acknowledged, escalated");
  });
});

describe("stewards and messages", () => {
  const task = (status: string): StaffTask => ({ id: status, kind: "queue", text: `Task ${status}`, positionM: [0, 0], status, steward: "" }) as StaffTask;
  it("offers the next step for each task, and none when it is done", () => {
    const board = <StaffBoard live={run({ staff: ["suggested", "assigned", "arrived", "done"].map(task) })} operator />;
    expect(["Assign", "Mark arrived", "Mark done"].map((x) => !!button(board, x))).toEqual([true, true, true]);
    expect(html(board).match(/<button/g)).toHaveLength(3);
    expect(text(board)).toContain("Nobody is contacted.");
  });
  it("says that messages are not sent and which need a fluent reader", () => {
    const message = (reviewed: boolean) => ({ id: "m", planId: "p1", simTimeMs: 0, zoneId: "w", texts: { en: "Go to Exit 1.", hi: "..." }, reviewed: { en: reviewed }, status: "logged" }) as unknown as Announcement;
    expect(text(<AnnouncementList live={run()} venue={venue} />)).toContain("sends nothing");
    const page = text(<AnnouncementList live={run({ announcements: [message(true)] })} venue={venue} />);
    expect(page).toContain("Logged, not sent.");
    expect(page).toContain("Go to Exit 1.\nWest");
    expect(page).not.toContain("fluent");
    expect(text(<AnnouncementList live={run({ announcements: [message(false)] })} venue={venue} />)).toContain("review by a fluent speaker");
  });
});
