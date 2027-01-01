import type { SessionSummary } from '../gateway/types.ts';

const key = 'nexus.chat.secondary.v1';

export function rememberSecondarySession(id: string | null) {
  try {
    if (id) window.sessionStorage.setItem(key, id);
    else window.sessionStorage.removeItem(key);
  } catch { /* Continue in memory when storage is disabled. */ }
}

export function savedSecondarySession() {
  try { return window.sessionStorage.getItem(key); } catch { return null; }
}

export function chooseSecondarySession(
  primary: string | null, sessions: readonly SessionSummary[], tabs: readonly string[], saved: string | null,
) {
  const visible = new Set(sessions.filter(s => !s.archived && s.sessionId !== primary).map(s => s.sessionId));
  // Never substitute another conversation for a deleted or unavailable saved tab.
  if (saved && saved !== primary) return tabs.includes(saved) && visible.has(saved) ? saved : undefined;
  return tabs.find(id => visible.has(id)) ?? visible.values().next().value;
}
