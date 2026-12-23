import { useCallback, useEffect, useRef, useState } from "react";
import { post, put } from "../api";
import { useStore } from "../store";
import type { ValidationResult, Venue } from "../types";

/** Saves one request at a time, 1.2 s after the last change, and checks the venue after each save. */
export default function useAutosave(v: Venue, editable: boolean) {
  const say = useStore((s) => s.say);
  const [saved, setSaved] = useState<"saved" | "saving" | "unsaved" | "conflict">("saved");
  const [check, setCheck] = useState<ValidationResult | null>(null);
  const stamp = useRef(v.updatedAt); // the version on the server that the next save replaces
  const saving = useRef(false);
  const latest = useRef(v);
  latest.current = v;
  const save = useCallback(async () => {
    if (saving.current) return;
    saving.current = true;
    const sent = latest.current;
    setSaved("saving");
    try {
      const r = await put<Venue>(`/venues/${sent.id}`, { ...sent, updatedAt: stamp.current });
      stamp.current = r.updatedAt;
      setSaved(latest.current === sent ? "saved" : "unsaved");
      setCheck(await post<ValidationResult>(`/venues/${sent.id}/validate`));
    } catch (e: any) {
      setSaved(e.code === "EDIT_CONFLICT" ? "conflict" : "unsaved");
      say(e.message, true);
    } finally { saving.current = false; }
  }, [say]);
  useEffect(() => {
    if (saved !== "unsaved" || !editable) return;
    const t = setTimeout(save, 1200);
    return () => clearTimeout(t);
  }, [saved, v, save, editable]);
  useEffect(() => { post<ValidationResult>(`/venues/${v.id}/validate`).then(setCheck).catch(() => {}); }, [v.id]);
  useEffect(() => {
    const warn = (e: BeforeUnloadEvent) => { if (saved === "unsaved" || saved === "saving") e.preventDefault(); };
    addEventListener("beforeunload", warn);
    return () => removeEventListener("beforeunload", warn);
  }, [saved]);
  const touch = useCallback(() => setSaved("unsaved"), []);
  return { saved, check, save, touch, stamp };
}
