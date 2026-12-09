import { useEffect, useState } from "react";
import type { ConversationSummary } from "./ConversationHistory";
import { parseSafeJson } from "./ErrorBoundary";

const KEY = "agent-chat-tabs";
const CLOSED_KEY = "agent-chat-tabs-closed";
export function useChatTabs(conversations: ConversationSummary[], selected: string | undefined, busy: boolean, select: (id: string) => unknown) {
  const [tabs, setTabs] = useState<string[]>(() => {
    try {
      const saved = parseSafeJson<unknown>(localStorage.getItem(KEY) || "[]", []);
      return Array.isArray(saved) ? [...new Set(saved.filter((id): id is string => typeof id === "string"))] : [];
    } catch { return []; }
  });
  const [allClosed, setAllClosed] = useState(() => {
    try { return localStorage.getItem(CLOSED_KEY) === "1"; } catch { return false; }
  });
  const resumeTabs = () => {
    setAllClosed(false);
    try { localStorage.removeItem(CLOSED_KEY); } catch { /* optional device preference */ }
  };
  const [closing, setClosing] = useState<string>();
  const closeAllTabs = () => {
    setClosing(undefined);
    setTabs([]);
    setAllClosed(true);
    try {
      localStorage.setItem(KEY, "[]");
      localStorage.setItem(CLOSED_KEY, "1");
    } catch { /* optional device preference */ }
  };
  useEffect(() => {
    if (allClosed || !conversations.length) return;
    const known = new Set(conversations.map(c => c.id));
    const next = tabs.filter(id => known.has(id) && !(id === closing && selected !== closing));
    if (selected && known.has(selected) && !next.includes(selected)) next.push(selected);
    if (closing && (selected !== closing || !busy)) setClosing(undefined);
    if (next.length !== tabs.length || next.some((id, i) => id !== tabs[i])) setTabs(next);
    try { localStorage.setItem(KEY, JSON.stringify(next)); } catch { /* optional device preference */ }
  }, [allClosed, conversations, selected, busy, closing, tabs]);
  const closeTab = (id: string) => {
    const remaining = tabs.filter(tab => tab !== id);
    if (!tabs.includes(id)) return;
    if (!remaining.length) {
      closeAllTabs();
      return;
    }
    if (id === selected) {
      // Keep the active tab until the asynchronous switch succeeds. A failure
      // leaves it open, rather than removing it and immediately adding it back.
      setClosing(id);
      select(remaining[Math.max(0, tabs.indexOf(id) - 1)]);
    } else setTabs(remaining);
  };
  return {tabs, closeTab, closeAllTabs, allClosed, resumeTabs};
}
