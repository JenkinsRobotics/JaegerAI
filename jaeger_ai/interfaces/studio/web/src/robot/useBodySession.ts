/** Adapt the existing body host's contracts; never creates an agent or renderer. */
import { useEffect, useRef, useState } from "react";
import { api } from "../api";
import type { ActivityEvent } from "../Activity";
import {
  health,
  listen,
  loadConfig,
  say,
  interrupt,
  type Config,
  type Health,
} from "./agent";
import { empty, onEvent, sent, type AgentEvent } from "./chat";
import { voice } from "./voice";
import { bodyActivity } from "./activity";

export function useBodySession(config: Config) {
  const [cfg, setCfg] = useState(config),
    [chat, setChat] = useState(empty);
  const [status, setStatus] = useState<Health | null>(null),
    [error, setError] = useState("");
  const [feed, setFeed] = useState<ActivityEvent[]>([]),
    [mic, setMic] = useState<boolean | null>(null);
  const [changing, setChanging] = useState(false);
  const stage = useRef<HTMLIFrameElement>(null),
    who = useRef<object>({});
  const player = useRef<ReturnType<typeof voice> | undefined>(undefined);
  const activity = useRef(bodyActivity());
  const record = (event: AgentEvent) => {
    const item = activity.current(event);
    if (item) setFeed((events) => [...events, item].slice(-300));
  };
  if (!player.current) player.current = voice();
  useEffect(() => {
    let active = true;
    const tick = () =>
      Promise.all([health(), loadConfig()])
        .then(([h, c]) => {
          if (active) {
            setStatus(h);
            setCfg(c);
          }
        })
        .catch(() => {
          if (active) setStatus(null);
        });
    void tick();
    const timer = setInterval(tick, 3000);
    return () => {
      active = false;
      clearInterval(timer);
      player.current?.stop();
    };
  }, []);
  useEffect(
    () =>
      listen((e: AgentEvent & { pcm?: string; rate?: number }) => {
        setChat((c) => onEvent(c, e));
        if (cfg.voice !== false && e.event === "audio" && e.pcm && e.rate)
          player.current?.play(e.pcm, e.rate);
        record(e);
      }),
    [cfg.voice],
  );
  useEffect(() => {
    const on = (event: MessageEvent) => {
      if (
        event.source !== stage.current?.contentWindow ||
        !cfg.stage ||
        event.origin !== new URL(cfg.stage, location.href).origin ||
        event.data?.jaegerUi !== "who"
      )
        return;
      who.current = event.data.who || {};
      if (typeof event.data.mic === "boolean") setMic(event.data.mic);
    };
    addEventListener("message", on);
    return () => removeEventListener("message", on);
  }, [cfg.stage]);
  const send = async (text: string) => {
    setError("");
    setChat((c) => sent(c, text));
    record({ event: "user", text });
    if (!(await say(text, who.current))) {
      setError("The body host could not accept this message.");
      setChat((c) => onEvent(c, { event: "done" }));
      record({
        event: "error",
        text: "The body host could not accept this message.",
      });
      record({ event: "done" });
      return false;
    }
    return true;
  };
  const stop = () => {
    player.current?.stop();
    void interrupt(who.current);
  };
  const newChat = async () => {
    setChanging(true);
    setError("");
    player.current?.stop();
    try {
      await api("/agent/new", {});
      setChat(empty);
      setFeed([]);
      activity.current = bodyActivity();
    } catch (e) {
      setError(String(e));
    } finally {
      setChanging(false);
    }
  };
  const toggleMic = () => {
    if (cfg.stage)
      stage.current?.contentWindow?.postMessage(
        { jaegerUi: "mic" },
        new URL(cfg.stage, location.href).origin,
      );
  };
  return {
    cfg,
    chat,
    status,
    error,
    setError,
    feed,
    mic,
    stage,
    changing,
    send,
    stop,
    newChat,
    toggleMic,
  };
}
