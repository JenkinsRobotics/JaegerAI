import { toSessionSummary } from './rest.ts';
import type { SessionSummary } from './types.ts';

/** The general list excludes private chats. Revalidate saved IDs without invoking session creation. */
export async function restoreDirectTabs(origin: string, token: string, ids: string[]): Promise<SessionSummary[]> {
  const requested = new Set(ids.filter(id => id.startsWith('sess_bot_') && id.length <= 256).slice(0, 32));
  if (!requested.size) return [];
  const query = new URLSearchParams();
  for (const id of requested) query.append('id', id);
  const response = await fetch(origin + '/v1/sessions/with-agent?' + query, {
    cache: 'no-store', redirect: 'error', headers: token ? { Authorization: 'Bearer ' + token } : {},
  });
  if (!response.ok) return [];
  const data = await response.json();
  if (data?.ok !== true || !Array.isArray(data.sessions)) return [];
  const found: SessionSummary[] = [];
  for (const raw of data.sessions) {
    const row = toSessionSummary(raw);
    if (!row?.isHome || row.archived || !row.agentId || row.sessionId !== row.canonicalSessionId) continue;
    if (requested.delete(row.sessionId)) found.push(row);
  }
  return found;
}
