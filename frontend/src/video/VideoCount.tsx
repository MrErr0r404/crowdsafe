import { useEffect, useRef, useState } from "react";
import { del, get, post } from "../api";
import { can, Empty, Failed, Loading, useLoad } from "../components/ui";
import { clock } from "../live/model";
import { useStore } from "../store";
import type { Venue, Zone } from "../types";
import { openZones } from "../zones";
import AreaForm from "./AreaForm";
import { sampleAt, type Doc, type Draft, type Pt, type Sample } from "./model";
import Picture from "./Picture";
import Results from "./Results";

interface Past { id: string; status: string; createdAt: string; name: string }

export default function VideoCount() {
  const { venueId, say } = useStore();
  const venue = useLoad(() => get<Venue>(`/venues/${venueId}`), [venueId]);
  const past = useLoad(() => get<Past[]>("/videos"), []);
  const [file, setFile] = useState<{ file: File; url: string } | null>(null);
  const [areas, setAreas] = useState<Draft[]>([]);
  const [doc, setDoc] = useState<Doc | null>(null);
  const [sending, setSending] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => () => { if (file) URL.revokeObjectURL(file.url); }, [file]);
  usePolling(doc, (d) => { setDoc(d); if (d.status !== "running") past.reload(); }, setError);

  const reset = () => { setDoc(null); setError(""); };
  const choose = (f: File) => { reset(); setAreas([]); setFile({ file: f, url: URL.createObjectURL(f) }); };
  const run = async () => {
    const form = new FormData();
    form.append("file", file!.file);
    form.append("setup", JSON.stringify({ venueId, areas: areas.map((a) => ({ zoneId: a.zoneId, corners: a.corners, sideAM: Number(a.a), sideBM: Number(a.b) })) }));
    setSending(true);
    reset();
    try { setDoc(await post<Doc>("/videos", form)); } catch (e: any) { setError(e.message); } finally { setSending(false); }
  };
  const open = (id: string) => get<Doc>(`/videos/${id}`).then((d) => { reset(); setFile(null); setDoc(d); }).catch((e) => setError(e.message));
  const remove = (id: string) => del(`/videos/${id}`).then(() => { reset(); past.reload(); say("Video count deleted."); }).catch((e) => say(e.message, true));
  const counting = sending || doc?.status === "running";
  if (venue.error) return <Failed error={venue.error} retry={venue.reload} />;

  return (
    <div className="page">
      <h1>Count people in a video</h1>
      <p>Counts people in a recorded video and applies the same risk levels and forecast as a simulated run. It stores counts and anonymous positions. It never recognises faces, and it deletes the uploaded video when counting ends.</p>
      <div className="row">
        <VenueSelect off={!!doc || areas.length > 0} />
        <VideoSelect off={counting} choose={choose} />
        <Earlier list={past.data ?? []} off={counting} open={open} />
      </div>
      {!file && !doc && <Empty title="No video open.">Use a fixed camera that looks down on the crowd. You need the real size of one rectangle of floor in the picture.</Empty>}
      <Watch key={file?.url ?? doc?.id} file={file} doc={doc} zones={openZones(venue.data)} areas={areas} setAreas={setAreas} sending={sending} run={run} error={error} />
      {doc && !counting && <Finish label={file ? "Change the marked areas" : "Close"} close={reset} remove={() => remove(doc.id)} />}
    </div>
  );
}

/** Asks for the latest result every 1.5 s while a count runs. */
function usePolling(doc: Doc | null, update: (d: Doc) => void, fail: (message: string) => void) {
  useEffect(() => {
    if (doc?.status !== "running") return;
    const id = setTimeout(() => get<Doc>(`/videos/${doc.id}`).then(update).catch((e) => fail(e.message)), 1500);
    return () => clearTimeout(id);
  }, [doc]);
}

function Finish({ label, close, remove }: { label: string; close: () => void; remove: () => void }) {
  const user = useStore((s) => s.user);
  return <div className="buttons"><button onClick={close}>{label}</button>{can(user?.role, "supervisor") && <button onClick={remove}>Delete this count</button>}</div>;
}

function VenueSelect({ off }: { off: boolean }) {
  const { venueId, set } = useStore();
  const list = useLoad(() => get<{ id: string; name: string }[]>("/venues"), []);
  if (list.error) return <Failed error={list.error} retry={list.reload} />;
  return <label>Venue <select value={venueId} disabled={off} onChange={(e) => set({ venueId: e.target.value })}>{list.data?.map((v) => <option key={v.id} value={v.id}>{v.name}</option>)}</select></label>;
}

function VideoSelect({ off, choose }: { off: boolean; choose: (f: File) => void }) {
  const user = useStore((s) => s.user);
  return <label>Video (MP4, MOV or WebM)<input type="file" accept="video/mp4,video/quicktime,video/webm" disabled={off || !can(user?.role, "operator")} onChange={(e) => { const f = e.target.files?.[0]; if (f) choose(f); }} /></label>;
}

function Earlier({ list, off, open }: { list: Past[]; off: boolean; open: (id: string) => void }) {
  if (!list.length) return null;
  return <label>Earlier counts <select value="" disabled={off} onChange={(e) => e.target.value && open(e.target.value)}><option value="">Open</option>{list.map((p) => <option key={p.id} value={p.id}>{p.name}, {new Date(p.createdAt).toLocaleString()}, {p.status}</option>)}</select></label>;
}

interface WatchProps { file: { file: File; url: string } | null; doc: Doc | null; zones: Zone[]; areas: Draft[]; setAreas: (a: Draft[]) => void; sending: boolean; run: () => void; error: string }

/** One video or one earlier count: the picture, the areas and the results. */
function Watch({ file, doc, zones, areas, setAreas, sending, run, error }: WatchProps) {
  const [size, setSize] = useState<Pt | null>(null);
  const [bad, setBad] = useState(false);
  const [marking, setMarking] = useState<Pt[] | null>(null);
  const [t, setT] = useState(0);
  const video = useRef<HTMLVideoElement>(null);
  const add = (corners: Pt[]) => {
    setAreas([...areas, { corners, zoneId: zones.find((z) => !areas.some((a) => a.zoneId === z.id))?.id ?? "", a: "", b: "" }]);
    setMarking(null);
  };
  const seek = (x: number) => { setT(x); if (video.current) { video.current.pause(); video.current.currentTime = x; } };
  const now = doc ? sampleAt(doc.samples, t) : undefined;
  return <>
    {bad && <Failed error="This browser cannot play the video. Save it as MP4 (H.264) and try again." />}
    {file && !bad && <Picture video={video} file={file} size={size} areas={(doc?.areas ?? areas).map((a) => a.corners as Pt[])} people={doc && peopleIn(now)}
      onSize={setSize} onBad={() => setBad(true)} onTime={setT} onArea={add} marking={marking} setMarking={setMarking} />}
    {size && !bad && !doc && <AreaForm zones={zones} areas={areas} setAreas={setAreas} marking={marking} setMarking={setMarking} sending={sending} run={run} />}
    {error && <Failed error={error} />}
    {doc && <Progress doc={doc} />}
    {doc && now && <Counted doc={doc} now={now} t={t} seek={seek} watching={!!file} />}
  </>;
}

function Counted({ doc, now, t, seek, watching }: { doc: Doc; now: Sample; t: number; seek: (t: number) => void; watching: boolean }) {
  return <>
    <h2>{doc.name}, {doc.venueName}</h2>
    {!watching && <label>Moment in the video: {clock(t * 1000)}<input type="range" min={0} max={doc.samples.at(-1)!.t} step={1} value={t} onChange={(e) => seek(Number(e.target.value))} /></label>}
    <Results key={doc.id} doc={doc} now={now} seek={seek} watching={watching} />
  </>;
}

const peopleIn = (s?: Sample): Pt[] => s?.people ?? [];

function Progress({ doc }: { doc: Doc }) {
  if (doc.status === "failed") return <Failed error={doc.error} />;
  if (doc.status !== "running") return null;
  const counted = doc.samples.at(-1), what = doc.done ? `${Math.round(doc.done * 100)}% counted` : counted ? `${clock(counted.t * 1000)} of video counted` : "Starting the person detector";
  return <><Loading what={what} /><progress max={1} value={doc.done || undefined} /></>;
}
