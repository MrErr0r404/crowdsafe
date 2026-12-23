import { useEffect, useState } from "react";
import { get, post } from "./api";
import { Failed, Loading } from "./components/ui";
import Editor from "./editor/Editor";
import Live from "./live/Live";
import Audit from "./report/Audit";
import Compare from "./report/Compare";
import Settings from "./report/Settings";
import Replay from "./replay/Replay";
import Sandbox from "./sandbox/Sandbox";
import VideoCount from "./video/VideoCount";
import EntryPlanner from "./entry/EntryPlanner";
import { useStore, type Role, type Screen } from "./store";

const SCREENS: [Screen, string, () => React.JSX.Element][] = [
  ["editor", "Venue editor", Editor], ["audit", "Safety audit", Audit], ["entry", "Entry planner", EntryPlanner], ["live", "Live operations", Live], ["sandbox", "What-if sandbox", Sandbox], ["video", "Video count", VideoCount], ["compare", "Compare", Compare], ["replay", "Replay and report", Replay], ["settings", "Settings", Settings],
];

export default function App() {
  const { user, screen, set, toast, notice, live, runId, closeRun } = useStore();
  const [meta, setMeta] = useState<{ demo: boolean; notice: string } | null>(null);
  const [error, setError] = useState("");
  const boot = async () => {
    setError("");
    try {
      const m = await get<{ demo: boolean; notice: string }>("/meta");
      set({ notice: m.notice });
      const u = await get<{ name: string; role: Role }>("/auth/me").catch((e) => { if (e.status === 401) return null; throw e; });
      set({ user: u });
      setMeta(m);
      const open = sessionStorage.getItem("runId");
      if (u && open) get<any>(`/runs/${open}`).then((r) => r.active ? useStore.getState().openRun(open, r.venue) : sessionStorage.removeItem("runId")).catch(() => sessionStorage.removeItem("runId"));
    } catch (e: any) { setError(e.message); }
  };
  useEffect(() => { boot(); }, []);
  if (error) return <Failed error={error} retry={boot} />;
  if (!meta) return <Loading what="Starting CrowdSafe" />;
  if (!user) return <SignIn demo={meta.demo} notice={meta.notice} />;
  const Page = SCREENS.find((s) => s[0] === screen)![2];
  const waiting = Object.values(live.plans).some((p) => p.status === "proposed");
  return (
    <div className="app">
      <header className="top">
        <strong className="brand">CrowdSafe</strong>
        <nav aria-label="Screens">{SCREENS.map(([k, n]) => <a key={k} href={`#/${k}`} aria-current={screen === k ? "page" : undefined}>{n}{k === "live" && runId && screen !== "live" && waiting && <span className="dot" title="A plan is waiting"> ●</span>}</a>)}</nav>
        <span className="spacer" />
        <span className="dim">{user.name}, {user.role}</span>
        <button className="small" onClick={() => { closeRun(); post("/auth/logout").finally(() => set({ user: null })); }}>Sign out</button>
      </header>
      <div className="body"><Page /></div>
      <footer className="notice">{notice}</footer>
      {toast && <div className={toast.bad ? "toast bad" : "toast"} role={toast.bad ? "alert" : "status"}>{toast.text}</div>}
    </div>
  );
}

const ROLES: [Role, string, string][] = [["viewer", "Viewer", "Watch dashboards and replays"], ["operator", "Operator", "Run scenarios, report incidents, approve routine plans"], ["supervisor", "Supervisor", "Also approve full evacuation and change thresholds"]];

function SignIn({ demo, notice }: { demo: boolean; notice: string }) {
  const set = useStore((s) => s.set);
  const [f, setF] = useState({ name: "", password: "" });
  const [error, setError] = useState("");
  const go = (path: string, body: object) => post<{ name: string; role: Role }>(path, body).then((user) => set({ user })).catch((e) => setError(e.message));
  return (
    <main className="signin">
      <h1>CrowdSafe</h1>
      <p>Crowd monitoring and evacuation decision support.</p>
      {demo && <section><h2>Try the demo as</h2>{ROLES.map(([r, n, d]) => <button key={r} className="listrow" onClick={() => go("/auth/demo", { role: r })}><strong>{n}</strong><span>{d}</span></button>)}</section>}
      <section><h2>Sign in with an account</h2><form onSubmit={(e) => { e.preventDefault(); go("/auth/login", f); }}>
        <label>Name<input required autoComplete="username" value={f.name} onChange={(e) => setF({ ...f, name: e.target.value })} /></label>
        <label>Password<input required type="password" autoComplete="current-password" value={f.password} onChange={(e) => setF({ ...f, password: e.target.value })} /></label>
        <button className="primary">Sign in</button></form></section>
      {error && <p className="warn" role="alert">{error}</p>}
      <p className="dim">{notice}</p>
    </main>
  );
}
