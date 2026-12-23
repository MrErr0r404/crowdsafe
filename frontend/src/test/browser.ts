// Unit tests run in Node. This is the little of a browser that the app touches when it loads.
const memory = () => {
  const m = new Map<string, string>();
  return { getItem: (k: string) => m.get(k) ?? null, setItem: (k: string, v: string) => { m.set(k, v); }, removeItem: (k: string) => { m.delete(k); }, clear: () => m.clear() };
};
const listeners: Record<string, (() => void)[]> = {};
Object.assign(globalThis, {
  location: { hash: "", protocol: "http:", host: "test" }, localStorage: memory(), sessionStorage: memory(),
  matchMedia: () => ({ matches: false }), // a wide screen, so controls are not switched off
  window: globalThis,
  addEventListener: (type: string, f: () => void) => { (listeners[type] ??= []).push(f); },
  dispatch: (type: string) => (listeners[type] ?? []).forEach((f) => f()),
});
