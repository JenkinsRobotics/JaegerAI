export async function workRequest<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(path, { ...init, cache: 'no-store' });
  const body = await response.json().catch(() => ({}));
  if (!response.ok || body.ok !== true) throw new Error(body.error || 'Gateway data unavailable');
  return body as T;
}

export const workSources = {
  goals:'/v1/memory/goals', board:'/v1/autonomy/board', digest:'/v1/autonomy/digest', agents:'/v1/autonomy/subagents'
} as const;
