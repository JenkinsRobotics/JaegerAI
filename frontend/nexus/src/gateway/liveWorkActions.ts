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

  // 1. Existing session steer route
  if (target.sessionId) {
    const res = await fetchImpl(
      '/v1/sessions/' + encodeURIComponent(target.sessionId) + '/steer',
      {
        method: 'POST',
        cache: 'no-store',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ prompt: cleanPrompt, existing_only: false }),
      },
    );
    const body = (await res.json().catch(() => ({}))) as Record<string, unknown>;
    if (res.ok && body.ok !== false) {
      return {
        ok: true,
        via: 'session_steer',
        message: 'Steering guidance sent to active session.',
      };
    }
    throw new Error(typeof body.error === 'string' ? body.error : 'Session steer failed (' + res.status + ').');
  }

  // 2. Existing subagent steer route
  if (target.agentId) {
    const res = await fetchImpl(
      '/v1/autonomy/subagents/' + encodeURIComponent(target.agentId) + '/message',
      {
        method: 'POST',
        cache: 'no-store',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ message: cleanPrompt, kind: 'steer' }),
      },
    );
    const body = (await res.json().catch(() => ({}))) as Record<string, unknown>;
    if (res.ok && body.ok !== false) {
      return {
        ok: true,
        via: 'subagent_message',
        message: 'Steering guidance sent to subagent ' + target.agentId + '.',
      };
    }
    throw new Error(typeof body.error === 'string' ? body.error : 'Subagent steer failed (' + res.status + ').');
  }

  // 3. Proposed plan-level steer hook
  if (target.projectId && target.planId) {
    const res = await fetchImpl(
      '/v1/projects/' +
        encodeURIComponent(target.projectId) +
        '/plans/' +
        encodeURIComponent(target.planId) +
        '/steer',
      {
        method: 'POST',
        cache: 'no-store',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ prompt: cleanPrompt }),
      },
    );
    if (res.status === 404 || res.status === 405 || res.status === 501) {
      return {
        ok: false,
        via: 'plan_steer_hook',
        endpointUnavailable: true,
        message: 'Plan-level steer requires an active session or the /v1/projects/{project_id}/plans/{plan_id}/steer gateway hook.',
      };
    }
    const body = (await res.json().catch(() => ({}))) as Record<string, unknown>;
    if (!res.ok || body.ok === false) {
      throw new Error(typeof body.error === 'string' ? body.error : 'Plan steer failed (' + res.status + ').');
    }
    return {
      ok: true,
      via: 'plan_steer',
      message: 'Steering guidance recorded on plan.',
    };
  }

  throw new Error('No active session, subagent, or plan selected to steer.');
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
