// Typed API adapter for persistent Goals (/v1/memory/goals).

export type GoalStatus = 'planned' | 'active' | 'paused' | 'completed' | 'abandoned';

export interface PersistentGoal {
  goal_id: string;
  domain: string;
  title: string;
  status: GoalStatus;
  priority: number;
  checkpoint: Record<string, unknown>;
  notes: string;
  updated_at: number;
}

export interface CreateGoalInput {
  title: string;
  domain?: string;
  priority?: number;
  notes?: string;
  status?: GoalStatus;
}

export interface UpdateGoalInput {
  title?: string;
  status?: GoalStatus;
  notes?: string;
}

type Raw = Record<string, unknown>;

const VALID_STATUSES = new Set<GoalStatus>(['planned', 'active', 'paused', 'completed', 'abandoned']);

function str(v: unknown, fallback = ''): string {
  return typeof v === 'string' ? v : typeof v === 'number' ? String(v) : fallback;
}

export function normalizeGoal(raw: unknown): PersistentGoal {
  const r = (raw && typeof raw === 'object' ? raw : {}) as Raw;
  const rawStatus = str(r.status, 'active').trim().toLowerCase() as GoalStatus;
  const status: GoalStatus = VALID_STATUSES.has(rawStatus) ? rawStatus : 'active';
  const checkpoint =
    r.checkpoint && typeof r.checkpoint === 'object' && !Array.isArray(r.checkpoint)
      ? (r.checkpoint as Record<string, unknown>)
      : {};
  return {
    goal_id: str(r.goal_id) || str(r.id),
    domain: str(r.domain, 'business'),
    title: str(r.title),
    status,
    priority: typeof r.priority === 'number' && Number.isFinite(r.priority) ? r.priority : 2,
    checkpoint,
    notes: str(r.notes),
    updated_at: typeof r.updated_at === 'number' && Number.isFinite(r.updated_at) ? r.updated_at : 0,
  };
}

async function goalJsonReq<T>(path: string, init?: RequestInit, fetchImpl: typeof fetch = fetch): Promise<T> {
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
    throw new Error(typeof body.error === 'string' ? body.error : 'Goal request failed (' + res.status + ')');
  }
  return body as T;
}

export async function listGoals(
  opts?: { status?: GoalStatus | ''; domain?: string },
  fetchImpl?: typeof fetch,
): Promise<PersistentGoal[]> {
  const params = new URLSearchParams();
  if (opts?.status) params.set('status', opts.status);
  if (opts?.domain) params.set('domain', opts.domain);
  const qs = params.toString();
  const url = '/v1/memory/goals' + (qs ? '?' + qs : '');
  const data = await goalJsonReq<{ goals?: unknown[] }>(url, { method: 'GET' }, fetchImpl);
  return Array.isArray(data.goals) ? data.goals.map(normalizeGoal) : [];
}

export async function createGoal(
  input: CreateGoalInput,
  fetchImpl?: typeof fetch,
): Promise<PersistentGoal> {
  const data = await goalJsonReq<{ goal: unknown }>(
    '/v1/memory/goals',
    { method: 'POST', body: JSON.stringify(input) },
    fetchImpl,
  );
  return normalizeGoal(data.goal);
}

export async function updateGoal(
  goalId: string,
  patch: UpdateGoalInput,
  fetchImpl?: typeof fetch,
): Promise<PersistentGoal> {
  if (!goalId) throw new Error('Goal id is required.');
  const data = await goalJsonReq<{ goal: unknown }>(
    '/v1/memory/goals/' + encodeURIComponent(goalId),
    { method: 'PATCH', body: JSON.stringify(patch) },
    fetchImpl,
  );
  return normalizeGoal(data.goal);
}
