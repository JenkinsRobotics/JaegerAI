import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "../api";
import { WorkBoard } from "./WorkBoard";
import { SubAgents } from "./SubAgents";
import { Autonomy } from "./Autonomy";
import { Proposals } from "./Proposals";
import { CurrentWork } from "./CurrentWork";
import type { Work, BoardData } from "./types";

const titles = {
  board: "Work board",
  subagents: "Sub-agents",
  cadence: "Autonomy",
  proposals: "Proposals",
};
export function WorkCenter({
  view,
  tick,
}: {
  view: "board" | "subagents" | "cadence" | "proposals";
  tick: string;
}) {
  const [work, setWork] = useState<Work | null>(null),
    [data, setData] = useState<BoardData | null>(null);
  const [error, setError] = useState(""),
    [loadError, setLoadError] = useState(""),
    [busy, setBusy] = useState(false);
  const sequence = useRef(0);
  const refresh = useCallback(async () => {
    const request = ++sequence.current;
    const [w, b] = await Promise.allSettled([
      api<Work>("/api/workspace/work"),
      view === "subagents"
        ? Promise.resolve(null)
        : api<BoardData>("/api/work/board"),
    ]);
    if (request !== sequence.current) return;
    if (w.status === "fulfilled") setWork(w.value);
    if (b.status === "fulfilled") setData(b.value);
    const failure = [w, b].find((result) => result.status === "rejected");
    setLoadError(failure?.status === "rejected" ? String(failure.reason) : "");
    if (failure?.status === "rejected") throw failure.reason;
  }, [view]);
  useEffect(() => {
    let inFlight = false;
    const load = async () => {
      if (inFlight) return;
      inFlight = true;
      try {
        await refresh();
      } catch {
        // refresh records connection failures separately from action feedback.
      } finally {
        inFlight = false;
      }
    };
    void load();
    const timer = setInterval(load, 2500);
    return () => {
      ++sequence.current;
      clearInterval(timer);
    };
  }, [tick, refresh]);
  const act = async (fn: () => Promise<void>) => {
    setBusy(true);
    setError("");
    try {
      await fn();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  };
  const props = work && data ? { work, data, busy, act, refresh } : null;
  return (
    <div className="workspace agent-space work-center">
      <header className="space-heading">
        <div>
          <h2>{titles[view]}</h2>
          <p>{work ? work.state.robot_name : "Loading work…"}</p>
        </div>
        <button
          aria-label="Refresh Agent space"
          disabled={busy}
          onClick={() => void act(refresh)}
        >
          ↻
        </button>
      </header>
      <CurrentWork current={work?.current} disconnected={!!loadError} />
      {(error || loadError) && (
        <p role="alert" className="workspace-feedback error">
          {error || loadError}
        </p>
      )}
      {view === "subagents" && work && (
        <SubAgents work={work} busy={busy} act={act} refresh={refresh} />
      )}
      {view !== "subagents" &&
        props &&
        (view === "board" ? (
          <WorkBoard {...props} />
        ) : view === "cadence" ? (
          <Autonomy {...props} />
        ) : (
          <Proposals {...props} />
        ))}
    </div>
  );
}
