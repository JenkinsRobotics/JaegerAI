import type { Gateway, SessionSummary } from '../gateway/index.ts';

const primaryKey = 'nexus.chat.primary.v1';

export function rememberPrimarySession(id: string) {
  try { window.sessionStorage.setItem(primaryKey, id); } catch { /* Optional storage. */ }
}

export function reloadSessionId() {
  try {
    const navigation = window.performance.getEntriesByType('navigation')[0] as PerformanceNavigationTiming;
    return navigation?.type === 'reload' ? window.sessionStorage.getItem(primaryKey) ?? undefined : undefined;
  } catch { return undefined; }
}

// A reload continues this window. The startup preference applies to a fresh launch.
// Null means intentionally blank. Undefined means no primary conversation exists yet.
export async function chooseStartupSession(gateway: Gateway, sessions: SessionSummary[], resume?: string) {
  const visible = (id: string) => sessions.find(s => s.sessionId === id && !s.archived)?.sessionId;
  if (resume && visible(resume)) return resume;
  try {
    const legacy = gateway as Gateway & {getSettingsSection?: (tab: string) => Promise<Record<string, unknown>>};
    const settings = gateway.settings ? await gateway.settings.read('sessions') : await legacy.getSettingsSection?.('sessions');
    if (settings?.start_view === 'new') return null;
    if (settings?.start_view === 'last') {
      const last = visible(window.localStorage.getItem('jaeger.nexus.lastSessionId') || '');
      if (last) return last;
    }
  } catch { /* Offline settings or storage. Use the visible primary below. */ }
  return sessions.find(s => (s.isDispatcher || s.isDispatch) && !s.archived)?.sessionId
    ?? sessions.filter(s => !s.archived && !s.isGroup && (!s.agentId || ['jaeger', 'default'].includes(s.agentId)))
      .sort((a,b) => b.updatedAt - a.updatedAt)[0]?.sessionId;
}
