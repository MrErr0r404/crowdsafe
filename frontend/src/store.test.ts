import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { frames, useStore } from "./store";
import type { Venue } from "./types";

class Socket {
  static all: Socket[] = [];
  binaryType = "";
  onmessage: (e: { data: unknown }) => void = () => {};
  onclose: (e: { code: number }) => void = () => {};
  closed = false;
  constructor(readonly url: string) { Socket.all.push(this); }
  close() { this.closed = true; }
  tell(m: object) { this.onmessage({ data: JSON.stringify(m) }); }
}
const state = useStore.getState, last = () => Socket.all.at(-1)!;
const status = (seq: number, simTimeMs = 5000) => ({ type: "heartbeat", seq, simTimeMs, payload: { status: "running", speed: 2 } });

beforeEach(() => {
  vi.useFakeTimers();
  vi.stubGlobal("WebSocket", Socket);
  Socket.all = [];
  state().openRun("r1", { id: "room" } as Venue);
});
afterEach(() => { state().closeRun(); vi.useRealTimers(); vi.unstubAllGlobals(); });

describe("the live connection", () => {
  it("connects to the run and follows it", () => {
    expect(last().url).toBe("ws://test/ws/v1/runs/r1?lastSeq=0");
    expect(state().link).toBe("connecting");
    last().tell(status(7));
    expect([state().link, state().live.status, state().live.speed, state().heardAt > 0]).toEqual(["open", "running", 2, true]);
  });
  it("reconnects after a second and asks only for what it missed", () => {
    last().tell(status(7));
    last().onclose({ code: 1006 });
    expect(state().link).toBe("lost");
    vi.advanceTimersByTime(1000);
    expect([Socket.all.length, last().url]).toEqual([2, "ws://test/ws/v1/runs/r1?lastSeq=7"]);
    expect(state().link).toBe("lost"); // still, until the server answers
    last().tell(status(8));
    expect(state().link).toBe("open");
  });
  it("leaves a run that has ended on the server, and says so", () => {
    last().onclose({ code: 4409 });
    expect([state().runId, state().toast?.bad, state().toast?.text]).toEqual(["", true, "That run is no longer active. You can open it in Replay."]);
    vi.advanceTimersByTime(5000);
    expect(Socket.all).toHaveLength(1);
  });
  it("ignores a connection it has already left", () => {
    const old = last();
    state().openRun("r2", { id: "room" } as Venue);
    old.tell(status(99));
    old.onclose({ code: 1006 });
    expect([old.closed, state().runId, state().live.seq, state().link]).toEqual([true, "r2", 0, "connecting"]);
  });
  it("sends positions straight to the map, and clears them on leaving", () => {
    const drawn = vi.fn(), b = new ArrayBuffer(16);
    new DataView(b).setUint32(0, 0x43534631);
    frames.listeners.add(drawn);
    last().onmessage({ data: b });
    expect([frames.current?.n, drawn.mock.calls.length]).toEqual([0, 1]);
    last().onmessage({ data: new ArrayBuffer(2) }); // damaged: keep the last good one
    expect(frames.current?.n).toBe(0);
    state().closeRun();
    expect(frames.current).toBeNull();
    frames.listeners.delete(drawn);
  });
});

describe("what is remembered", () => {
  it("keeps the venue and colours for next time, and the open run for this window", () => {
    state().set({ venueId: "hall", palette: "safe" });
    expect([localStorage.getItem("venueId"), localStorage.getItem("palette"), sessionStorage.getItem("runId")]).toEqual(['"hall"', '"safe"', "r1"]);
    state().closeRun();
    expect(sessionStorage.getItem("runId")).toBeNull();
  });
  it("shows a message for a while, a bad one longer", () => {
    state().say("Saved.");
    vi.advanceTimersByTime(4000);
    expect(state().toast).toBeNull();
    state().say("Failed.", true);
    vi.advanceTimersByTime(4000);
    expect(state().toast?.text).toBe("Failed.");
  });
  it("follows the address, and ignores a screen that does not exist", () => {
    for (const [hash, screen] of [["#/audit", "audit"], ["#/nothing", "live"]]) {
      location.hash = hash;
      (globalThis as any).dispatch("hashchange");
      expect(state().screen).toBe(screen);
    }
  });
});
