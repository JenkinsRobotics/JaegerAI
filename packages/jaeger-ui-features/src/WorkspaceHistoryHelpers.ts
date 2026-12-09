import type { MutableRefObject } from "react";
import type { ChatMessage } from "@jaeger/ui-protocol";
import type { PrependAnchor, useStickToBottom } from "@jaeger/ui-kit";
import { characterLibrary } from "./characters";
import { transcriptMessages, type HistoryPage, type useGatewaySessionController } from "./SessionControllers";
import type { IdentitySnapshot } from "./SessionControllersTypes";

export function buildLoadedTopics(messages: ChatMessage[]) {
  return messages.flatMap((m, i) =>
    m.role === "user" && m.record_id !== undefined
      ? [
          {
            id: m.record_id,
            created_at: m.created_at,
            excerpt: m.content.slice(0, 300),
            reply: messages[i + 1]?.role === "assistant" ? messages[i + 1].content.slice(0, 400) : undefined,
          },
        ]
      : [],
  );
}

export function buildRecentToolTasks(messages: ChatMessage[]) {
  const items: Array<{ id: string; toolName: string; status: string; durationMs?: number; recordId?: number }> = [];
  for (let mi = messages.length - 1; mi >= 0 && items.length < 8; mi -= 1) {
    const m = messages[mi];
    for (let pi = m.parts.length - 1; pi >= 0 && items.length < 8; pi -= 1) {
      const part = m.parts[pi];
      if (part.type === "tool") {
        items.push({
          id: `${m.id}:${part.callId || pi}`,
          toolName: part.toolName,
          status: part.status,
          durationMs: part.durationMs,
          recordId: m.record_id,
        });
      }
    }
  }
  return items;
}

export async function loadOlderHistoryPages({
  baseUrl,
  targetId,
  sess,
  stick,
  prependAnchorRef,
  prependTxRef,
  timelineTarget,
  setHighlightedTopicId,
}: {
  baseUrl: string;
  targetId?: number;
  sess: ReturnType<typeof useGatewaySessionController>;
  stick: ReturnType<typeof useStickToBottom>;
  prependAnchorRef: MutableRefObject<PrependAnchor | null>;
  prependTxRef: MutableRefObject<number>;
  timelineTarget: MutableRefObject<number | undefined>;
  setHighlightedTopicId: (id: number | undefined) => void;
}) {
  const store = sess.storeRef.current;
  if (sess.olderCursor === undefined || sess.olderLoadingRef.current || !store) {
    if (targetId !== undefined && sess.olderCursor === undefined) {
      sess.setHistoryError("This topic is no longer in the conversation log.");
    }
    return;
  }
  sess.olderLoadingRef.current = true;
  sess.setLoadingOlder(true);
  sess.setHistoryError("");
  try {
    let cursor: number | undefined = sess.olderCursor;
    const pages: ChatMessage[][] = [];
    let found = false;
    do {
      const response = await fetch(
        `${baseUrl}/v1/sessions/${encodeURIComponent(sess.activeSessionId)}/messages?page=latest&before_id=${cursor}`,
      );
      if (!response.ok) throw new Error("Could not load earlier messages.");
      const page: HistoryPage = await response.json();
      if (sess.storeRef.current !== store) return;
      pages.unshift(transcriptMessages(sess.activeSessionId, page));
      found = page.messages.some((m) => m.id === targetId);
      cursor = page.has_older ? page.messages[0]?.id : undefined;
    } while (targetId !== undefined && !found && cursor !== undefined && cursor > targetId);

    if (targetId !== undefined && found) {
      timelineTarget.current = targetId;
      setHighlightedTopicId(targetId);
    } else {
      prependAnchorRef.current = stick.capturePrependAnchor(undefined, `jaeger_prepend_${++prependTxRef.current}`);
    }
    store.prependHistory(pages.flat());
    sess.setOlderCursor(cursor);
    if (targetId !== undefined && !found) sess.setHistoryError("This topic is no longer in the conversation log.");
  } catch {
    if (sess.storeRef.current === store) sess.setHistoryError("Could not load earlier messages. Try again.");
  } finally {
    if (sess.storeRef.current === store) {
      sess.olderLoadingRef.current = false;
      sess.setLoadingOlder(false);
    }
  }
}

export async function switchGatewayCharacter(baseUrl: string, identity: IdentitySnapshot, cid: string) {
  const preset = characterLibrary.find((c) => c.character_id === cid);
  const body =
    preset && !identity.characters?.[cid]
      ? { character_id: preset.character_id, name: preset.name, style: preset.style, voice_id: preset.voice_id, activate: true }
      : { character_id: cid || null, activate_only: true };
  const r = await fetch(`${baseUrl}/v1/identity/character`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  const d = await r.json();
  if (!r.ok || !d.identity) throw new Error(d.error || "Could not change character.");
  return d.identity as IdentitySnapshot;
}
