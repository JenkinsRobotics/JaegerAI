import type { Gateway, SessionSummary } from '../gateway/types.ts';

// One strip per browser window. Persist identifiers, never titles or transcripts.
const key = 'nexus.chat.open.v1';
type StoragePort = Pick<Storage, 'getItem' | 'setItem'>;
function windowStorage() {
  try { return window.sessionStorage; } catch { return null; }
}
export function createChatTabs(storage: StoragePort | null = windowStorage()) {
  // The general sessions list intentionally omits canonical teammate DMs.
  // Share only their verified tab labels across panes, never an approval or transcript.
  const direct = new Map<string, SessionSummary>();
  let ids: string[] = [];
  try {
    const raw: unknown = JSON.parse(storage?.getItem(key) ?? '[]');
    if (Array.isArray(raw)) ids = [...new Set(raw.filter(id => typeof id === 'string' && id.trim()))];
  } catch { /* Invalid or inaccessible storage: start in memory. */ }
  const listeners = new Set<() => void>();
  function commit(next: string[]) {
    ids = next;
    try { storage?.setItem(key, JSON.stringify(ids)); } catch { /* Keep in memory. */ }
    listeners.forEach(notify => notify());
  }
  return {
    async loadSessions(gateway: Gateway, restore: boolean) {
      const directIds = restore ? ids.filter(id => id.startsWith('sess_bot_') && !direct.has(id)) : [];
      const [sessions, restored] = await Promise.all([
        gateway.listSessions(),
        directIds.length ? gateway.restoreDirectTabs?.(directIds).catch(() => []) : undefined,
      ]);
      for (const row of restored ?? []) {
        if (ids.includes(row.sessionId) && directIds.includes(row.sessionId)) this.rememberDirect(row);
      }
      return this.withOpenDirect(sessions);
    },
    rememberDirect(session: SessionSummary) {
      const { sessionId, agentId, canonicalSessionId, title, updatedAt, isHome } = session;
      if (!agentId || !isHome || sessionId !== canonicalSessionId || !sessionId.startsWith('sess_bot_')) return;
      direct.set(sessionId, {sessionId, canonicalSessionId, title, updatedAt, isHome, agentId});
    },
    withOpenDirect(sessions: SessionSummary[]) {
      const known = new Set(sessions.map(s => s.sessionId));
      const extra = [...direct.values()].filter(s => ids.includes(s.sessionId) && !known.has(s.sessionId));
      return extra.length ? [...sessions, ...extra] : sessions;
    },
    snapshot: () => ids,
    subscribe(notify: () => void) {
      listeners.add(notify);
      return () => { listeners.delete(notify); };
    },
    open(id: string) { if (id && !ids.includes(id)) commit([...ids, id]); },
    close(id: string) { direct.delete(id); if (ids.includes(id)) commit(ids.filter(k => k !== id)); },
  };
}
export const openChatTabs = createChatTabs();
