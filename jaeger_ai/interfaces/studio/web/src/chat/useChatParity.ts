import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { api } from "../api";

type Checkpoint = { id: string; message_id: number; title: string; summary: string; pinned: boolean; project: string };
const EMPTY_CHECKPOINTS: Checkpoint[] = [];

export function useCheckpoints(session: string | undefined, lastTurn: number | undefined, enabled: boolean, onError: (error: string) => void) {
  const [version, refresh] = useState(0);
  const [data, setData] = useState<{ session?: string; checkpoints: Checkpoint[] }>({ checkpoints: EMPTY_CHECKPOINTS });
  const [busy, setBusy] = useState(false);
  const lastSeen = useRef<{ session: string; turn: number } | undefined>(undefined);
  const current = useMemo(
    () => (data.session === session ? data.checkpoints : EMPTY_CHECKPOINTS),
    [data.session, data.checkpoints, session],
  );
  const stateRef = useRef({ busy, current, onError });
  stateRef.current = { busy, current, onError };

  useEffect(() => {
    if (!enabled || !session || !lastTurn) return;
    let active = true;
    void api<{ checkpoints: Checkpoint[] }>("/api/chat/checkpoints", { session }).then(
      (result) => { if (active) setData({ session, checkpoints: result.checkpoints }); },
      () => undefined,
    );
    return () => { active = false; };
  }, [session, lastTurn, enabled, version]);

  useEffect(() => {
    if (!enabled || !session || !lastTurn) return;
    if (lastSeen.current?.session !== session) {
      lastSeen.current = { session, turn: lastTurn };
      return;
    }
    if (lastSeen.current.turn === lastTurn) return;
    const timer = window.setTimeout(() => {
      lastSeen.current = { session, turn: lastTurn };
      if (typeof document !== "undefined" && document.hidden) return;
      void api("/api/chat/checkpoints", { session, action: "refresh" }).then(
        () => refresh(n => n + 1), () => undefined,
      );
    }, 2400);
    return () => window.clearTimeout(timer);
  }, [session, lastTurn, enabled]);

  const change = useCallback(async (action: "pin" | "refresh", message_id?: number) => {
    if (!session || stateRef.current.busy) return;
    setBusy(true);
    try {
      await api("/api/chat/checkpoints", {
        session,
        action,
        message_id,
        pinned: !stateRef.current.current.some(c => c.message_id === message_id && c.pinned),
      });
      refresh(n => n + 1);
    } catch (error) {
      stateRef.current.onError(String(error));
    } finally {
      setBusy(false);
    }
  }, [session]);

  return useMemo(() => ({ current, busy, change }), [current, busy, change]);
}

export function useNextPrompt(session: string | undefined, reply: string, ready: boolean, enabled: boolean) {
  const [hint, setHint] = useState<{ session?: string; reply: string; text: string }>();
  useEffect(() => {
    if (!enabled || !ready || !session || !reply) return;
    let active = true;
    const timer = window.setTimeout(() => {
      if (typeof document !== "undefined" && document.hidden) return;
      void api<{ responses?: { ok: boolean; content?: string }[] }>("/api/chat/suggest", { reply: reply.slice(-1600) }).then(result => {
        const response = result.responses?.[0], text = response?.content?.trim();
        if (active && response?.ok && text && text.length <= 240) setHint({ session, reply, text });
      }, () => undefined);
    }, 700);
    return () => { active = false; window.clearTimeout(timer); };
  }, [session, reply, ready, enabled]);
  return enabled && ready && hint && hint.session === session && hint.reply === reply ? hint.text : "";
}
