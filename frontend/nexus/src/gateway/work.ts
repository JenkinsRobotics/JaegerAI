export async function workRequest<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(path, { ...init, cache: 'no-store' });
  const body = await response.json().catch(() => ({}));
  if (!response.ok || body.ok !== true) {
    if (path === '/v1/board' && response.status === 409) throw new BoardDisabled();
    throw new Error(body.error || 'Gateway data unavailable');
  }
  return body as T;
}

export const workSources = {
  goals:'/v1/memory/goals', board:'/v1/autonomy/board', digest:'/v1/autonomy/digest', agents:'/v1/autonomy/subagents'
} as const;

export class BoardDisabled extends Error {}

export async function dispatcherJobs(init: RequestInit) {
  const {session_id} = await workRequest<{session_id:string}>('/v1/chat/session/dispatch', init);
  if (!session_id || typeof session_id !== 'string') throw new Error('Dispatcher unavailable');
  return '/v1/sessions/' + encodeURIComponent(session_id) + '/jobs';
}
