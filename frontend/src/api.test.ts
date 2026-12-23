import { afterEach, describe, expect, it, vi } from "vitest";
import { get, post } from "./api";

const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
const server = (...replies: (Response | Error)[]) => {
  const f = vi.fn(async (_url: string, _init: RequestInit) => { const r = replies.shift()!; if (r instanceof Error) throw r; return r; });
  vi.stubGlobal("fetch", f);
  return f;
};
afterEach(() => vi.unstubAllGlobals());

describe("talking to the server", () => {
  it("repeats a dropped read once", async () => {
    const f = server(new Error("dropped"), json({ ok: 1 }));
    expect(await get("/x")).toEqual({ ok: 1 });
    expect(f).toHaveBeenCalledTimes(2);
  });
  it("never repeats a change that could then happen twice", async () => {
    const f = server(new Error("dropped"));
    await expect(post("/x", {})).rejects.toMatchObject({ code: "OFFLINE" });
    expect(f).toHaveBeenCalledTimes(1);
  });
  it("repeats a change that carries a key, with the same key", async () => {
    const f = server(new Error("dropped"), json({ ok: 1 }));
    await post("/x", { a: 1 }, true);
    const keys = f.mock.calls.map(([, init]) => (init.headers as Record<string, string>)["Idempotency-Key"]);
    expect(keys[0]).toBeTruthy();
    expect(keys[1]).toBe(keys[0]);
  });
  it("passes on the server's own message, and copes without one", async () => {
    server(json({ code: "IN_USE", message: "Delete the scenarios first." }, 409), new Response("oops", { status: 502 }));
    await expect(get("/x")).rejects.toMatchObject({ code: "IN_USE", message: "Delete the scenarios first.", status: 409 });
    await expect(get("/x")).rejects.toMatchObject({ code: "HTTP_ERROR", status: 502 });
  });
  it("sends a file as a form, without a JSON header", async () => {
    const f = server(json({})), form = new FormData();
    await post("/x", form);
    expect(f.mock.calls[0][1].body).toBe(form);
    expect(f.mock.calls[0][1].headers).toEqual({});
  });
});
