import { useEffect, useRef, useState } from "react";
import { api } from "../api";

type Checkpoint = { id: string; message_id: number; title: string; summary: string; pinned: boolean; project: string };
export function useCheckpoints(session: string | undefined, lastTurn: number | undefined, enabled: boolean, onError: (error: string) => void) {
  const [version, refresh] = useState(0);
  const [data, setData] = useState<{ session?: string; checkpoints: Checkpoint[] }>({ checkpoints: [] });
  const [busy, setBusy] = useState(false);
  const lastSeen = useRef<{ session: string; turn: number }>();
  const current = data.session === session ? data.checkpoints : [];
  useEffect(() => {
    if (!enabled || !session || !lastTurn) return;
    let current = true;
    void api<{ checkpoints: Checkpoint[] }>("/api/chat/checkpoints", { session }).then(
      (result) => { if (current) setData({ session, checkpoints: result.checkpoints }); },
      () => undefined,
    );
    return () => { current = false; };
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
      void api("/api/chat/checkpoints", { session, action: "refresh" }).then(
        () => refresh(n => n + 1), () => undefined,
      );
    }, 2400);
    return () => window.clearTimeout(timer);
  }, [session, lastTurn, enabled]);

  async function change(action: "pin" | "refresh", message_id?: number) {
    if (!session || busy) return;
    setBusy(true);
    try {
      await api("/api/chat/checkpoints", { session, action, message_id, pinned: !current.some(c => c.message_id === message_id && c.pinned) });
      refresh(n => n + 1);
    } catch (error) { onError(String(error)); }
    finally { setBusy(false); }
  }
  return { current, busy, change };
}

export function useNextPrompt(session: string | undefined, reply: string, ready: boolean, enabled: boolean) {
  const [hint, setHint] = useState<{ session?: string; reply: string; text: string }>();
  useEffect(() => {
    if (!enabled || !ready || !session || !reply) return;
    let active = true;
    const timer = window.setTimeout(() => {
      void api<{ responses?: { ok: boolean; content?: string }[] }>("/api/chat/suggest", { reply: reply.slice(-1600) }).then(result => {
        const response = result.responses?.[0], text = response?.content?.trim();
        if (active && response?.ok && text && text.length <= 240) setHint({ session, reply, text });
      }, () => undefined);
    }, 700);
    return () => { active = false; window.clearTimeout(timer); };
  }, [session, reply, ready, enabled]);
  return enabled && ready && hint && hint.session === session && hint.reply === reply ? hint.text : "";
}
