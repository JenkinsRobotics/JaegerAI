import { useEffect, useState } from "react";
import type { ConversationSummary } from "./ConversationHistory";

const KEY = "agent-chat-tabs";
export function useChatTabs(conversations: ConversationSummary[], selected: string | undefined, busy: boolean, select: (id: string) => unknown) {
  const [tabs, setTabs] = useState<string[]>(() => {
    try {
      const saved = JSON.parse(localStorage.getItem(KEY) || "[]");
      return Array.isArray(saved) ? [...new Set(saved.filter((id): id is string => typeof id === "string"))] : [];
    } catch { return []; }
  });
  const [closing, setClosing] = useState<string>();
  useEffect(() => {
    if (!conversations.length) return;
    const known = new Set(conversations.map(c => c.id));
    const next = tabs.filter(id => known.has(id) && !(id === closing && selected !== closing));
    if (selected && known.has(selected) && !next.includes(selected)) next.push(selected);
    if (closing && (selected !== closing || !busy)) setClosing(undefined);
    if (next.length !== tabs.length || next.some((id, i) => id !== tabs[i])) setTabs(next);
    try { localStorage.setItem(KEY, JSON.stringify(next)); } catch { /* optional device preference */ }
  }, [conversations, selected, busy, closing, tabs]);
  const closeTab = (id: string) => {
    const remaining = tabs.filter(tab => tab !== id);
    if (!remaining.length || (busy && id === selected)) return;
    if (id === selected) {
      // Keep the active tab until the asynchronous switch succeeds. A failure
      // leaves it open, rather than removing it and immediately adding it back.
      setClosing(id);
      select(remaining[Math.max(0, tabs.indexOf(id) - 1)]);
    } else setTabs(remaining);
  };
  return {tabs, closeTab};
}
