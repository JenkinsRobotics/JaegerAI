// Typed gateway transport for GET /v1/work/live and SSE /v1/events/global (work.* deltas).
// Lives inside src/gateway/ to keep all backend HTTP/SSE calls behind the gateway boundary.

import type { LiveWorkSnapshot } from '../work/liveWorkContract.ts';
import type { EventSourceFactory, EventSourceLike } from './global-events.ts';

export type { EventSourceFactory, EventSourceLike };

export interface FetchLiveWorkOptions {
  projectId?: string;
  receiptsLimit?: number;
}

export function buildLiveWorkSnapshotUrl(options?: FetchLiveWorkOptions): string {
  const params = new URLSearchParams();
  if (options?.projectId) params.set('project_id', options.projectId);
  if (typeof options?.receiptsLimit === 'number' && Number.isFinite(options.receiptsLimit)) {
    params.set('receipts_limit', String(Math.max(1, Math.min(50, Math.trunc(options.receiptsLimit)))));
  }
  const qs = params.toString();
  return qs ? `/v1/work/live?${qs}` : '/v1/work/live';
}

async function jsonReq<T>(path: string, init?: RequestInit, fetchImpl: typeof fetch = fetch): Promise<T> {
  const res = await fetchImpl(path, {
    ...init,
    cache: 'no-store',
    headers: {
      'Content-Type': 'application/json',
      ...(init?.headers ?? {}),
    },
  });
  const body = (await res.json().catch(() => ({}))) as Record<string, unknown>;
  if (!res.ok || body.ok === false) {
    throw new Error(typeof body.error === 'string' ? body.error : `Live work request failed (${res.status})`);
  }
  return body as T;
}

export async function fetchLiveWorkSnapshot(
  options?: FetchLiveWorkOptions,
  fetchImpl?: typeof fetch,
): Promise<LiveWorkSnapshot> {
  const data = await jsonReq<{ ok?: boolean; snapshot?: LiveWorkSnapshot }>(
    buildLiveWorkSnapshotUrl(options),
    { method: 'GET' },
    fetchImpl,
  );
  if (!data || !data.snapshot || typeof data.snapshot !== 'object') {
    throw new Error('Live work snapshot missing from response');
  }
  return data.snapshot;
}

export function getDefaultEventSourceFactory(): EventSourceFactory | null {
  if (typeof (globalThis as { EventSource?: unknown }).EventSource !== 'function') {
    return null;
  }
  const ES = (globalThis as unknown as { EventSource: new (url: string) => EventSourceLike }).EventSource;
  return (url: string) => new ES(url);
}
