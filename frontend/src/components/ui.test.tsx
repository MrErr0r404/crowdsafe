import { afterEach, describe, expect, it, vi } from "vitest";
import { html, text } from "../test/sample";
import { can, COLORS, Failed, LEVEL_TEXT, LevelIcon, LevelTag, Verdict, type Level } from "./ui";

const levels = Object.keys(LEVEL_TEXT) as Level[];
afterEach(() => vi.unstubAllGlobals());

describe("risk levels on screen", () => {
  it("differ in shape and in words, not only in colour", () => {
    const shapes = levels.map((level) => html(<LevelIcon level={level} />).replace(/#[0-9a-f]{6}/g, ""));
    expect(new Set(shapes).size).toBe(levels.length);
    expect(new Set(levels.map((level) => text(<LevelTag level={level} />))).size).toBe(levels.length);
  });
  it("have their own colour in both palettes", () => {
    for (const palette of Object.values(COLORS)) expect(new Set(levels.map((l) => palette[l])).size).toBe(levels.length);
  });
  it("mark a result with a sign and a word", () => {
    expect(["pass", "warning", "fail"].map((r) => text(<Verdict r={r} />))).toEqual(["● Pass", "▲ Warning", "◆ Fail"]);
  });
});

describe("who may act", () => {
  it("follows the role", () => {
    const roles = [undefined, "viewer", "operator", "supervisor"];
    expect(roles.map((r) => can(r, "operator"))).toEqual([false, false, true, true]);
    expect(roles.map((r) => can(r, "supervisor"))).toEqual([false, false, false, true]);
  });
  it("switches every control off on a small screen", () => {
    vi.stubGlobal("matchMedia", () => ({ matches: true }));
    expect(can("supervisor", "operator")).toBe(false);
  });
});

it("an error is announced and can be tried again", () => {
  expect(html(<Failed error="Offline." />)).toContain('role="alert"');
  expect(html(<Failed error="Offline." />)).not.toContain("<button");
  expect(text(<Failed error="Offline." retry={() => {}} />)).toContain("Try again");
});
