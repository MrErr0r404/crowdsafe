import { useStore } from "../store";
import Operations from "./Operations";
import Starter from "./Starter";

export default function Live() {
  const runId = useStore((s) => s.runId);
  return runId ? <Operations /> : <Starter />;
}
