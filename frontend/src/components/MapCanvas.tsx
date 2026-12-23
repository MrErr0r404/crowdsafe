import { useEffect, useRef } from "react";
import { useStore } from "../store";
import { inside, openZones, type P } from "../zones";
import { drawMap, type Scene, type View } from "./draw";
import { COLORS } from "./ui";

export interface MapProps extends Scene {
  subscribe?: (cb: () => void) => () => void;
  onZone?: (id: string | null) => void;
  onPoint?: (p: P) => void; // set while the operator is placing something
  label: string;
}

export default function MapCanvas(props: MapProps) {
  const ref = useRef<HTMLCanvasElement>(null);
  const latest = useRef(props);
  latest.current = props;
  const palette = useStore((s) => s.palette);
  const view = useRef<View | null>(null);
  const dirty = useRef<() => void>(() => {});
  const zoom = useRef<(factor: number) => void>(() => {});

  useEffect(() => {
    const canvas = ref.current!;
    const ctx = canvas.getContext("2d")!;
    const heat = document.createElement("canvas");
    let raf = 0;
    const draw = () => {
      raf = 0;
      const p = latest.current, dpr = devicePixelRatio || 1, w = canvas.clientWidth, h = canvas.clientHeight;
      if (!w || !h) return;
      if (canvas.width !== Math.round(w * dpr) || canvas.height !== Math.round(h * dpr)) {
        canvas.width = Math.round(w * dpr);
        canvas.height = Math.round(h * dpr);
      }
      if (!view.current) {
        const s = Math.min((w - 48) / p.venue.widthM, (h - 40) / p.venue.heightM);
        view.current = { scale: s, x: (w - p.venue.widthM * s) / 2, y: (h - p.venue.heightM * s) / 2 };
      }
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      drawMap(ctx, p, view.current, w, h, COLORS[palette], heat, () => dirty.current());
    };
    const ask = () => { raf ||= requestAnimationFrame(draw); };
    dirty.current = ask;
    const size = new ResizeObserver(() => { if (!moved) view.current = null; ask(); });
    size.observe(canvas);
    const off = latest.current.subscribe?.(ask);

    let drag: { x: number; y: number; vx: number; vy: number } | null = null, moved = false, click = false;
    const metres = (e: MouseEvent): P => {
      const r = canvas.getBoundingClientRect(), q = view.current!;
      return [(e.clientX - r.left - q.x) / q.scale, (e.clientY - r.top - q.y) / q.scale];
    };
    const down = (e: PointerEvent) => {
      if (!view.current || e.button > 1) return;
      drag = { x: e.clientX, y: e.clientY, vx: view.current.x, vy: view.current.y };
      click = e.button === 0;
      canvas.setPointerCapture(e.pointerId);
    };
    const move = (e: PointerEvent) => {
      if (!drag || Math.hypot(e.clientX - drag.x, e.clientY - drag.y) < 4) return;
      click = false;
      moved = true;
      view.current = { ...view.current!, x: drag.vx + e.clientX - drag.x, y: drag.vy + e.clientY - drag.y };
      ask();
    };
    const up = (e: PointerEvent) => {
      if (drag && click) {
        const p = latest.current, q = metres(e);
        if (p.onPoint) p.onPoint(q);
        else p.onZone?.(openZones(p.venue).find((z) => inside(q, z.polygonM as P[]))?.id ?? null);
      }
      drag = null;
    };
    const wheel = (e: WheelEvent) => {
      e.preventDefault();
      if (!view.current) return;
      const r = canvas.getBoundingClientRect();
      zoomAt(Math.exp(-e.deltaY * 0.0012), e.clientX - r.left, e.clientY - r.top);
    };
    const zoomAt = (by: number, mx: number, my: number) => {
      const q = view.current;
      if (!q) return;
      const s = Math.max(1, Math.min(80, q.scale * by)), f = s / q.scale;
      moved = true;
      view.current = { scale: s, x: mx - (mx - q.x) * f, y: my - (my - q.y) * f };
      ask();
    };
    const fit = () => { moved = false; view.current = null; ask(); };
    zoom.current = (by) => (by ? zoomAt(by, canvas.clientWidth / 2, canvas.clientHeight / 2) : fit());
    canvas.addEventListener("pointerdown", down);
    canvas.addEventListener("pointermove", move);
    canvas.addEventListener("pointerup", up);
    canvas.addEventListener("wheel", wheel, { passive: false });
    canvas.addEventListener("dblclick", fit);
    ask();
    return () => {
      cancelAnimationFrame(raf);
      size.disconnect();
      off?.();
      canvas.removeEventListener("pointerdown", down);
      canvas.removeEventListener("pointermove", move);
      canvas.removeEventListener("pointerup", up);
      canvas.removeEventListener("wheel", wheel);
      canvas.removeEventListener("dblclick", fit);
    };
  }, [palette, props.venue.id, props.subscribe]);

  useEffect(() => dirty.current());
  return <>
    <canvas ref={ref} className={props.onPoint ? "map placing" : "map"} role="img" aria-label={props.label} />
    <div className="zoom" role="group" aria-label="Map zoom">
      <button aria-label="Zoom in" onClick={() => zoom.current(1.5)}>+</button><button aria-label="Zoom out" onClick={() => zoom.current(1 / 1.5)}>−</button><button onClick={() => zoom.current(0)}>Fit</button>
    </div>
  </>;
}
