import { describe, expect, it } from "vitest";
import { html, text } from "../test/sample";
import type { TimelineItem } from "./model";
import Timeline from "./Timeline";

const items: TimelineItem[] = [{ ms: 30_000, kind: "incident", text: "Exit blocked" }, { ms: 60_000, kind: "decision", text: "Plan p1 active" }];

describe("timeline", () => {
  it("places marks by time and describes each in words", () => {
    const page = html(<Timeline items={items} now={90_000} end={120_000} />);
    expect(page).toContain('aria-label="0:30 Exit blocked"');
    expect(page).toMatch(/left:25%[^>]*title="0:30/);
    expect(page).toContain("left:75%"); // now
  });
  it("shows the latest event while live, and a slider in a replay", () => {
    const live = <Timeline items={items} now={0} end={0} />, replay = <Timeline items={items} now={0} end={90_000} onSeek={() => {}} />;
    expect(text(live)).toContain("1:00 Plan p1 active");
    expect(html(live)).not.toContain('type="range"');
    expect(html(live)).toContain("disabled");
    expect(html(replay)).toContain('aria-label="Replay position"');
    expect(html(replay)).not.toContain("disabled");
    expect(text(<Timeline items={[]} now={0} end={0} />)).toContain("Nothing has happened yet.");
  });
});
