// Typed gateway adapters for Live Work artifact review actions:
// Approve plan (existing POST /v1/projects/{project_id}/plans/{plan_id}/action),
// Steer active run/subagent/plan (existing /v1/sessions/{id}/steer, /v1/autonomy/subagents/{id}/message,
// or proposed /v1/projects/{project_id}/plans/{plan_id}/steer), and fetch /v1/artifacts.

import { actOnProjectPlan, type ProjectPlanAction } from './projectsPlans.ts';

export interface ArtifactFileSummary {
  name: string;
  path: string;
  kind?: string;
  updatedAt?: number;
}

export interface SteerTarget {
  sessionId?: string;
  agentId?: string;
  projectId?: string;
  planId?: string;
}

export interface ActionOutcome {
  ok: boolean;
  via: string;
  message: string;
  endpointUnavailable?: boolean;
}

export async function approveWorkPlan(
  projectId: string,
  planId: string,
  planState?: string,
  fetchImpl: typeof fetch = fetch,
): Promise<ActionOutcome> {
  if (!projectId || !planId) {
    throw new Error('Plan approval requires both projectId and planId.');
  }
  const norm = (planState || '').trim().toLowerCase();
  const action: ProjectPlanAction = norm === 'paused' ? 'resume' : 'run';
  await actOnProjectPlan(projectId, planId, action, fetchImpl);
  return {
    ok: true,
    via: 'projects_plan_action',
    message: action === 'resume' ? 'Plan resumed.' : 'Plan approved and queued to run.',
  };
}

export async function steerWorkTarget(
  target: SteerTarget,
  prompt: string,
  fetchImpl: typeof fetch = fetch,
): Promise<ActionOutcome> {
  const cleanPrompt = prompt.trim();
  if (!cleanPrompt) {
    throw new Error('Enter steering guidance before sending.');
  }

  const attempts: {
    via: 'session_steer' | 'subagent_message' | 'plan_steer';
    method: 'POST';
    url: string;
    body: Record<string, unknown>;
    success: string;
    failure: string;
  }[] = [];

  if (target.sessionId) {
    attempts.push({
      via: 'session_steer',
      url: '/v1/sessions/' + encodeURIComponent(target.sessionId) + '/steer',
      method: 'POST' as const,
      body: { prompt: cleanPrompt, existing_only: false },
      success: 'Steering guidance sent to active session.',
      failure: 'Session steer failed',
    });
  }
  if (target.agentId) {
    attempts.push({
      via: 'subagent_message',
      url: '/v1/autonomy/subagents/' + encodeURIComponent(target.agentId) + '/message',
      method: 'POST' as const,
      body: { message: cleanPrompt, kind: 'steer' },
      success: 'Steering guidance sent to subagent ' + target.agentId + '.',
      failure: 'Subagent steer failed',
    });
  }
  if (target.projectId && target.planId) {
    attempts.push({
      via: 'plan_steer',
      url: '/v1/projects/' + encodeURIComponent(target.projectId) +
        '/plans/' + encodeURIComponent(target.planId) + '/steer',
      method: 'POST' as const,
      body: { prompt: cleanPrompt },
      success: 'Steering guidance recorded on plan.',
      failure: 'Plan steer failed',
    });
  }
  if (attempts.length === 0) {
    throw new Error('No active session, subagent, or plan selected to steer.');
  }

  const failures: string[] = [];
  let lastPlanUnavailable = false;
  for (const attempt of attempts) {
    let res: Response;
    try {
      res = await fetchImpl(attempt.url, {
        method: 'POST',
        cache: 'no-store',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(attempt.body),
      });
    } catch (err) {
      failures.push(attempt.failure + ': ' + (err instanceof Error ? err.message : 'network error'));
      continue;
    }
    const raw: unknown = await res.json().catch(() => null);
    const body = raw && typeof raw === 'object' && !Array.isArray(raw) ? raw as Record<string, unknown> : {};
    const idle = body.steered === false && body.mode === 'idle';
    if (res.ok && body.ok !== false && body.delivered !== false && !idle) {
      return { ok: true, via: attempt.via, message: attempt.success };
    }
    if (res.status === 401 || res.status === 403) {
      throw new Error(typeof body.error === 'string' ? body.error : attempt.failure + ' (' + res.status + ').');
    }
    failures.push(typeof body.error === 'string' ? body.error : attempt.failure + ' (' + res.status + ').');
    lastPlanUnavailable = attempt.via === 'plan_steer' &&
      (res.status === 404 || res.status === 405 || res.status === 501);
  }

  if (lastPlanUnavailable) {
    return {
      ok: false,
      via: 'plan_steer_hook',
      endpointUnavailable: true,
      message: [...failures.slice(0, -1),
        'Plan-level steer requires an active session or the /v1/projects/{project_id}/plans/{plan_id}/steer gateway hook.',
      ].join(' '),
    };
  }
  throw new Error(failures.join(' '));
}

export async function fetchLiveWorkArtifacts(
  fetchImpl: typeof fetch = fetch,
): Promise<ArtifactFileSummary[]> {
  try {
    const res = await fetchImpl('/v1/artifacts', { cache: 'no-store' });
    if (!res.ok) return [];
    const body = (await res.json().catch(() => ({}))) as Record<string, unknown>;
    const raw = Array.isArray(body.artifacts)
      ? body.artifacts
      : Array.isArray(body.items)
        ? body.items
        : [];
    return raw
      .filter((item): item is Record<string, unknown> => typeof item === 'object' && item !== null)
      .map((item) => ({
        name: typeof item.name === 'string' ? item.name : typeof item.path === 'string' ? item.path : 'artifact',
        path: typeof item.path === 'string' ? item.path : '',
        kind: typeof item.kind === 'string' ? item.kind : undefined,
        updatedAt: typeof item.updated_at === 'number' ? item.updated_at : undefined,
      }));
  } catch {
    return [];
  }
}
