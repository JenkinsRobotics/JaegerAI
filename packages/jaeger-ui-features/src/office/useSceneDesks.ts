import { useEffect, useMemo, useRef, useState } from "react";
import { actionFor, type Action, type Desk } from "./behavior";

export type SceneDesk = Desk & { sceneAction: Action };
export type Activity = {
  id: string;
  activity?: string;
  currentTool?: string | null;
};
export type MotionMode = "auto" | "reduced" | "off";

export function useSceneDesks(
  desks: Desk[],
  activities: Activity[] | undefined,
  lastSeen: number,
): { sceneDesks: SceneDesk[]; connected: boolean } {
  const [now, setNow] = useState(Date.now);
  const idle = useRef(new Map<string, { state: string; since: number }>());
  useEffect(() => {
    const tick = () => {
      if (!document.hidden) setNow(Date.now());
    };
    const timer = setInterval(tick, 1000);
    const onVis = () => {
      if (!document.hidden) setNow(Date.now());
    };
    document.addEventListener("visibilitychange", onVis);
    return () => {
      clearInterval(timer);
      document.removeEventListener("visibilitychange", onVis);
    };
  }, []);
  const connected = lastSeen > 0 && now - lastSeen < 15000;
  const sceneDesks = useMemo(() => {
    const active = new Set(desks.map((d) => d.id));
    for (const key of idle.current.keys()) if (!active.has(key)) idle.current.delete(key);
    return desks.map((desk) => {
      const activity = activities?.find(
        (a) => a.id === desk.id || a.id === `spec_${desk.botId}` || a.id === `sub_${desk.agentId}`,
      );
      const state = connected ? `${desk.state}:${activity?.activity || ""}` : "offline";
      let entry = idle.current.get(desk.id);
      if (!entry || entry.state !== state) {
        entry = { state, since: now };
        idle.current.set(desk.id, entry);
      }
      const row = {
        ...desk,
        activity: activity?.activity,
        currentTool: activity?.currentTool,
      };
      return {
        ...row,
        sceneAction: actionFor(row, now - entry.since, connected),
      };
    });
  }, [desks, activities, connected, now]);
  return { sceneDesks, connected };
}

export function useOfficeMotion() {
  const [mode, setMode] = useState<MotionMode>(() => {
    try {
      const value = localStorage.getItem("jaeger.office.motion");
      return value === "reduced" || value === "off" ? value : "auto";
    } catch {
      return "auto";
    }
  });
  return [
    mode,
    (next: MotionMode) => {
      setMode(next);
      try {
        localStorage.setItem("jaeger.office.motion", next);
      } catch {
        /* storage disabled */
      }
    },
  ] as const;
}
