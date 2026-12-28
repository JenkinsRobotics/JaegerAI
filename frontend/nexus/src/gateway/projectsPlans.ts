// Typed API adapter for /v1/projects and /v1/projects/{id}/plans multi-step plans.

export interface ProjectRecord {
  id: string;
  name: string;
  description?: string;
  root_path?: string;
  status?: string;
  session_ids?: string[];
  created_at?: number;
  updated_at?: number;
}

export interface StepDeliverableCheck {
  ok?: boolean;
  artifacts?: Array<{ path?: string; exists?: boolean; non_empty?: boolean; [key: string]: unknown }>;
  error?: string;
  [key: string]: unknown;
}

export interface ProjectPlanStep {
  /** Normalized step id (backend summary steps use `item_id`). */
  id: string;
  item_id?: string;
  key?: string;
  title: string;
  state: string;
  owner?: string;
  summary?: string;
  result?: string;
  depends_on?: string[];
  deliverables?: string[];
  verification?: StepDeliverableCheck;
  live_deliverable_check?: StepDeliverableCheck | null;
}

export interface PlanProgress {
  done: number;
  verified: number;
  total: number;
  percent: number;
}

export interface ProjectPlanRecord {
  /** Normalized plan id (backend summary plans use `plan_id`; `_plan_view` uses `id`). */
  id: string;
  plan_id?: string;
  title: string;
  state?: string;
  status?: string;
  owner?: string;
  reason?: string;
  steps?: ProjectPlanStep[];
  progress?: { done?: number; total?: number };
}

export interface ProjectPlansSummary {
  project_id?: string;
  plans?: ProjectPlanRecord[];
  items?: ProjectPlanStep[];
  counts?: Record<string, number>;
  [key: string]: unknown;
}

export interface ProjectPlansResponse {
  ok: boolean;
  summary: ProjectPlansSummary;
  continuation?: Record<string, unknown>;
}

export interface CreateProjectPlanInput {
  title?: string;
  objective?: string;
  roadmap_id?: string;
  steps?: Array<{ title: string; owner?: string; deliverables?: string[] } | string>;
  owner?: string;
  reason?: string;
  auto_run?: boolean;
}

/** Exact TaskBoard.move_plan action enum (task_board.py:811-814). 'run' approves and enqueues a suggested plan. */
export type ProjectPlanAction = 'run' | 'pause' | 'resume' | 'cancel' | 'dismiss';

type Raw = Record<string, unknown>;

function str(value: unknown): string {
  return typeof value === 'string' ? value : typeof value === 'number' ? String(value) : '';
}

function normalizeDeliverables(raw: unknown): string[] {
  if (!Array.isArray(raw)) return [];
  return raw
    .map((item) => {
      if (typeof item === 'string') return item.trim();
      if (item && typeof item === 'object' && typeof (item as Raw).path === 'string') {
        return String((item as Raw).path).trim();
      }
      return '';
    })
    .filter(Boolean);
}

/** Normalize a backend step view (`item_id`) onto `id`. */
export function normalizePlanStep(raw: unknown): ProjectPlanStep {
  const r = (raw && typeof raw === 'object' ? raw : {}) as Raw;
  const id = str(r.item_id) || str(r.id);
  const verification =
    r.verification && typeof r.verification === 'object' && !Array.isArray(r.verification)
      ? (r.verification as StepDeliverableCheck)
      : undefined;
  const liveCheck =
    r.live_deliverable_check && typeof r.live_deliverable_check === 'object' && !Array.isArray(r.live_deliverable_check)
      ? (r.live_deliverable_check as StepDeliverableCheck)
      : null;
  return {
    ...(r as Partial<ProjectPlanStep>),
    id,
    item_id: id,
    key: typeof r.key === 'string' ? r.key : undefined,
    title: str(r.title),
    state: str(r.state),
    owner: typeof r.owner === 'string' ? r.owner : undefined,
    result: typeof r.result === 'string' ? r.result : undefined,
    depends_on: Array.isArray(r.depends_on) ? r.depends_on.map(str).filter(Boolean) : undefined,
    deliverables: normalizeDeliverables(r.deliverables),
    verification,
    live_deliverable_check: liveCheck,
  } as ProjectPlanStep;
}

/** Normalize a backend plan view (`plan_id` from get_project_execution_summary, `id` from _plan_view). */
export function normalizePlan(raw: unknown): ProjectPlanRecord {
  const r = (raw && typeof raw === 'object' ? raw : {}) as Raw;
  const id = str(r.plan_id) || str(r.id);
  const steps = Array.isArray(r.steps) ? r.steps.map(normalizePlanStep) : undefined;
  return {
    ...(r as Partial<ProjectPlanRecord>),
    id,
    plan_id: id,
    title: str(r.title),
    state: typeof r.state === 'string' ? r.state : undefined,
    owner: typeof r.owner === 'string' ? r.owner : undefined,
    steps,
  } as ProjectPlanRecord;
}

/** Compute step completion & deliverable verification progress for a project plan. */
export function computePlanProgress(plan: Pick<ProjectPlanRecord, 'steps' | 'progress'>): PlanProgress {
  const steps = Array.isArray(plan.steps) ? plan.steps : [];
  if (steps.length > 0) {
    let done = 0;
    let verified = 0;
    for (const step of steps) {
      const st = (step.state || '').trim().toLowerCase();
      if (st === 'done' || st === 'completed') done++;
      if (step.verification?.ok === true || step.live_deliverable_check?.ok === true) verified++;
    }
    const total = steps.length;
    return { done, verified, total, percent: Math.round((done / total) * 100) };
  }
  const done = typeof plan.progress?.done === 'number' ? plan.progress.done : 0;
  const total = typeof plan.progress?.total === 'number' ? plan.progress.total : 0;
  return {
    done,
    verified: 0,
    total,
    percent: total > 0 ? Math.round((done / total) * 100) : 0,
  };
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
    throw new Error(typeof body.error === 'string' ? body.error : 'Project request failed (' + res.status + ')');
  }
  return body as T;
}

export async function listProjects(fetchImpl?: typeof fetch): Promise<ProjectRecord[]> {
  const data = await jsonReq<{ projects?: ProjectRecord[] }>('/v1/projects', { method: 'GET' }, fetchImpl);
  return Array.isArray(data.projects) ? data.projects : [];
}

export async function createProject(
  input: { name: string; description?: string; root_path?: string },
  fetchImpl?: typeof fetch,
): Promise<ProjectRecord> {
  const data = await jsonReq<{ project: ProjectRecord }>(
    '/v1/projects',
    { method: 'POST', body: JSON.stringify(input) },
    fetchImpl,
  );
  return data.project;
}

export async function getProjectPlans(
  projectId: string,
  fetchImpl?: typeof fetch,
): Promise<ProjectPlansResponse> {
  const data = await jsonReq<ProjectPlansResponse>(
    '/v1/projects/' + encodeURIComponent(projectId) + '/plans',
    { method: 'GET' },
    fetchImpl,
  );
  const summary = (data.summary && typeof data.summary === 'object' ? data.summary : {}) as ProjectPlansSummary;
  return {
    ...data,
    summary: {
      ...summary,
      plans: Array.isArray(summary.plans) ? summary.plans.map(normalizePlan) : [],
    },
  };
}

export async function createProjectPlan(
  projectId: string,
  input: CreateProjectPlanInput,
  fetchImpl?: typeof fetch,
): Promise<{ ok: boolean; plan: ProjectPlanRecord }> {
  const data = await jsonReq<{ ok: boolean; plan: unknown }>(
    '/v1/projects/' + encodeURIComponent(projectId) + '/plans',
    { method: 'POST', body: JSON.stringify(input) },
    fetchImpl,
  );
  return { ok: data.ok, plan: normalizePlan(data.plan) };
}

export async function actOnProjectPlan(
  projectId: string,
  planId: string,
  action: ProjectPlanAction,
  fetchImpl?: typeof fetch,
): Promise<{ ok: boolean; plan: ProjectPlanRecord }> {
  if (!planId) throw new Error('Plan id is required for a plan action.');
  const data = await jsonReq<{ ok: boolean; plan: unknown }>(
    '/v1/projects/' + encodeURIComponent(projectId) + '/plans/' + encodeURIComponent(planId) + '/action',
    { method: 'POST', body: JSON.stringify({ action }) },
    fetchImpl,
  );
  return { ok: data.ok, plan: normalizePlan(data.plan) };
}

export async function verifyProjectStep(
  projectId: string,
  itemId: string,
  summary: string,
  fetchImpl?: typeof fetch,
): Promise<Record<string, unknown>> {
  return jsonReq<Record<string, unknown>>(
    '/v1/projects/' + encodeURIComponent(projectId) + '/steps/' + encodeURIComponent(itemId) + '/verify',
    { method: 'POST', body: JSON.stringify({ summary }) },
    fetchImpl,
  );
}

export async function resumeProject(
  projectId: string,
  fetchImpl?: typeof fetch,
): Promise<Record<string, unknown>> {
  return jsonReq<Record<string, unknown>>(
    '/v1/projects/' + encodeURIComponent(projectId) + '/resume',
    { method: 'POST', body: JSON.stringify({}) },
    fetchImpl,
  );
}

export function visiblePlanActions(statusOrState?: string | null): {
  canRun: boolean;
  canDismiss: boolean;
  canResume: boolean;
  canPause: boolean;
  canCancel: boolean;
} {
  const st = (statusOrState || 'suggested').trim().toLowerCase();
  return {
    canRun: st === 'suggested',
    canDismiss: st === 'suggested',
    canResume: st === 'paused',
    canPause: st === 'active',
    canCancel: st === 'active' || st === 'paused',
  };
}
