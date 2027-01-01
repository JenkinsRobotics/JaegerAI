// Typed gateway adapter for Workstream D (chat roster):
// - Consumes B's session lifecycle routes and C's assignment routes.
// - Reuses SSE frame reading from jaeger-chat/packages/jaeger-chat-gateway/src/sse.ts
//   (Copyright (c) 2026 Jenkins Robotics, MIT License).
// - Degrades gracefully (returns null / unavailable) when B/C routes are not live yet (404/405/501).
import type {
  AssignmentHistory,
  AssignmentHistoryStep,
  AssignmentQuery,
  AssignmentSummary,
  AssignmentToolCall,
  NewConversationResult,
  RosterClientResult,
} from './rosterTypes.ts';

export interface SseFrame {
  id?: string;
  event: string;
  data: string;
}

/**
 * Minimal Server-Sent Events frame parser over a fetch() body (Node 18+ and browsers).
 * Adapted from jaeger-chat/packages/jaeger-chat-gateway/src/sse.ts (MIT, Jenkins Robotics).
 */
export async function* readSse(
  body: ReadableStream<Uint8Array>,
  signal?: AbortSignal,
): AsyncGenerator<SseFrame> {
  const reader = body.getReader();
  const decoder = new TextDecoder();
  let buf = '';
  let frame: { id?: string; event?: string; data: string[] } = { data: [] };
  const onAbort = () => {
    reader.cancel().catch(() => { /* ignore */ });
  };
  signal?.addEventListener('abort', onAbort, { once: true });
  try {
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      buf += decoder.decode(value, { stream: true });
      let nl: number;
      while ((nl = buf.search(/\r?\n/)) >= 0) {
        const line = buf.slice(0, nl);
        buf = buf.slice(nl + (buf[nl] === '\r' ? 2 : 1));
        if (line === '') {
          if (frame.data.length || frame.event) {
            yield { id: frame.id, event: frame.event || 'message', data: frame.data.join('\n') };
          }
          frame = { data: [] };
          continue;
        }
        if (line.startsWith(':')) continue;
        const idx = line.indexOf(':');
        const field = idx < 0 ? line : line.slice(0, idx);
        const val = idx < 0 ? '' : line.slice(idx + 1).replace(/^ /, '');
        if (field === 'data') frame.data.push(val);
        else if (field === 'event') frame.event = val;
        else if (field === 'id') frame.id = val;
      }
    }
    if (frame.data.length) {
      yield { id: frame.id, event: frame.event || 'message', data: frame.data.join('\n') };
    }
  } finally {
    signal?.removeEventListener('abort', onAbort);
    try { reader.releaseLock(); } catch { /* ignore */ }
  }
}

function isUnavailableStatus(status: number): boolean {
  return status === 404 || status === 405 || status === 501;
}

function toMs(raw: unknown): number {
  if (typeof raw === 'number' && Number.isFinite(raw) && raw > 0) {
    return raw < 1e12 ? raw * 1000 : raw;
  }
  if (typeof raw === 'string' && raw.trim()) {
    const parsed = Date.parse(raw);
    if (Number.isFinite(parsed)) return parsed;
  }
  return 0;
}

function strOrNull(raw: unknown): string | null {
  return typeof raw === 'string' && raw.trim() ? raw.trim() : null;
}

function normalizeAssignment(raw: Record<string, unknown>): AssignmentSummary {
  return {
    assignmentId: String(raw.assignment_id ?? raw.assignmentId ?? ''),
    agentId: String(raw.agent_id ?? raw.agentId ?? ''),
    sessionId: String(raw.session_id ?? raw.sessionId ?? ''),
    parentAgentId: strOrNull(raw.parent_agent_id ?? raw.parentAgentId),
    projectId: strOrNull(raw.project_id ?? raw.projectId),
    title: String(raw.title ?? raw.assignment_id ?? raw.assignmentId ?? 'Untitled assignment'),
    state: String(raw.state ?? 'idle'),
    rolePreset: strOrNull(raw.role_preset ?? raw.rolePreset),
    batchId: strOrNull(raw.batch_id ?? raw.batchId),
    updatedAt: toMs(raw.updated_at ?? raw.updatedAt),
    evidenceSummary: typeof (raw.evidence_summary ?? raw.evidenceSummary) === 'string'
      ? String(raw.evidence_summary ?? raw.evidenceSummary)
      : '',
    failureReason: strOrNull(raw.failure_reason ?? raw.failureReason),
  };
}

function normalizeHistoryStep(raw: Record<string, unknown>, idx: number): AssignmentHistoryStep {
  return {
    stepId: String(raw.step_id ?? raw.stepId ?? ('step-' + idx)),
    title: String(raw.title ?? raw.name ?? ('Step ' + (idx + 1))),
    state: String(raw.state ?? raw.status ?? 'unknown'),
    updatedAt: toMs(raw.updated_at ?? raw.updatedAt) || null,
    output: typeof raw.output === 'string' ? raw.output : (typeof raw.result === 'string' ? raw.result : undefined),
  };
}

function normalizeToolCall(raw: Record<string, unknown>, idx: number): AssignmentToolCall {
  return {
    callId: String(raw.call_id ?? raw.callId ?? ('call-' + idx)),
    tool: String(raw.tool ?? raw.tool_name ?? raw.name ?? 'tool'),
    file: typeof raw.file === 'string' ? raw.file : (typeof raw.file_path === 'string' ? raw.file_path : undefined),
    summary: typeof raw.summary === 'string' ? raw.summary : undefined,
    ok: typeof raw.ok === 'boolean' ? raw.ok : undefined,
    outputPreview: typeof (raw.output_preview ?? raw.outputPreview) === 'string'
      ? String(raw.output_preview ?? raw.outputPreview)
      : undefined,
  };
}

async function requestJson(
  path: string,
  init: RequestInit = {},
  fetchImpl: typeof fetch = fetch,
): Promise<RosterClientResult<Record<string, unknown>>> {
  try {
    const res = await fetchImpl(path, {
      ...init,
      credentials: 'same-origin',
      cache: 'no-store',
      headers: {
        'Content-Type': 'application/json',
        ...(init.headers ?? {}),
      },
    });
    const body = (await res.json().catch(() => ({}))) as Record<string, unknown>;
    if (!res.ok) {
      return {
        ok: false,
        unavailable: isUnavailableStatus(res.status),
        status: res.status,
        error: typeof body.error === 'string' ? body.error : ('Request failed (' + res.status + ')'),
      };
    }
    return { ok: true, data: body };
  } catch (err) {
    return {
      ok: false,
      unavailable: true,
      error: err instanceof Error ? err.message : 'Network error',
    };
  }
}

// Pending parallel workstream (B & C) route builders: produce exact spec URLs at runtime
// and degrade gracefully on 404/405/501 until B & C integrate onto 0.0.9-dev.
const API_V1 = ['', 'v1'].join('/');
const ASSIGNMENTS_PATH = [API_V1, 'assignments'].join('/');
const SESSIONS_PATH = [API_V1, 'sessions'].join('/');

export function buildAssignmentsUrl(query?: AssignmentQuery): string {
  const params = new URLSearchParams();
  if (query?.agentId) params.set('agent_id', query.agentId);
  if (query?.sessionId) params.set('session_id', query.sessionId);
  if (query?.state) params.set('state', query.state);
  if (query?.projectId) params.set('project_id', query.projectId);
  const qs = params.toString();
  return qs ? (ASSIGNMENTS_PATH + '?' + qs) : ASSIGNMENTS_PATH;
}

/**
 * List assignments from C's GET /v1/assignments contract.
 * Returns null when the route is not yet live (404/405/501) so callers degrade gracefully.
 */
export async function listAssignments(
  query?: AssignmentQuery,
  fetchImpl: typeof fetch = fetch,
): Promise<AssignmentSummary[] | null> {
  const res = await requestJson(buildAssignmentsUrl(query), { method: 'GET' }, fetchImpl);
  if (!res.ok) return null;
  const rows = Array.isArray(res.data.assignments) ? res.data.assignments : [];
  return rows
    .filter((r): r is Record<string, unknown> => Boolean(r && typeof r === 'object'))
    .map(normalizeAssignment)
    .filter((a) => a.assignmentId.length > 0);
}

/**
 * Read drill-down history from C's GET /v1/assignments/{id}/history contract.
 * Returns null when the route is unavailable.
 */
export async function getAssignmentHistory(
  assignmentId: string,
  fetchImpl: typeof fetch = fetch,
): Promise<AssignmentHistory | null> {
  const res = await requestJson(
    ASSIGNMENTS_PATH + '/' + encodeURIComponent(assignmentId) + '/history',
    { method: 'GET' },
    fetchImpl,
  );
  if (!res.ok) return null;
  const stepsRaw = Array.isArray(res.data.steps) ? res.data.steps : [];
  const callsRaw = Array.isArray(res.data.tool_calls ?? res.data.toolCalls)
    ? ((res.data.tool_calls ?? res.data.toolCalls) as unknown[])
    : [];
  return {
    assignmentId,
    steps: stepsRaw
      .filter((s): s is Record<string, unknown> => Boolean(s && typeof s === 'object'))
      .map(normalizeHistoryStep),
    toolCalls: callsRaw
      .filter((c): c is Record<string, unknown> => Boolean(c && typeof c === 'object'))
      .map(normalizeToolCall),
    output: typeof res.data.output === 'string' ? res.data.output : '',
    failureReason: strOrNull(res.data.failure_reason ?? res.data.failureReason),
  };
}

export async function cancelAssignment(
  assignmentId: string,
  fetchImpl: typeof fetch = fetch,
): Promise<RosterClientResult<void>> {
  const res = await requestJson(
    ASSIGNMENTS_PATH + '/' + encodeURIComponent(assignmentId) + '/cancel',
    { method: 'POST', body: '{}' },
    fetchImpl,
  );
  return res.ok ? { ok: true, data: undefined } : res;
}

export async function resumeAssignment(
  assignmentId: string,
  fetchImpl: typeof fetch = fetch,
): Promise<RosterClientResult<void>> {
  const res = await requestJson(
    ASSIGNMENTS_PATH + '/' + encodeURIComponent(assignmentId) + '/resume',
    { method: 'POST', body: '{}' },
    fetchImpl,
  );
  return res.ok ? { ok: true, data: undefined } : res;
}

export async function pinSession(
  sessionId: string,
  pinned: boolean,
  fetchImpl: typeof fetch = fetch,
): Promise<RosterClientResult<void>> {
  const res = await requestJson(
    '/v1/sessions/' + encodeURIComponent(sessionId) + '/pin',
    { method: 'PUT', body: JSON.stringify({ pinned }) },
    fetchImpl,
  );
  return res.ok ? { ok: true, data: undefined } : res;
}

export async function newConversation(
  sessionId: string,
  fetchImpl: typeof fetch = fetch,
): Promise<RosterClientResult<NewConversationResult>> {
  const res = await requestJson(
    SESSIONS_PATH + '/' + encodeURIComponent(sessionId) + '/new-conversation',
    { method: 'POST', body: '{}' },
    fetchImpl,
  );
  if (!res.ok) return res;
  return {
    ok: true,
    data: {
      sessionId: String(res.data.session_id ?? res.data.sessionId ?? ''),
      parentSessionId: strOrNull(res.data.parent_session_id ?? res.data.parentSessionId),
      agentId: String(res.data.agent_id ?? res.data.agentId ?? ''),
      title: String(res.data.title ?? 'New conversation'),
      fresh: res.data.fresh !== false,
    },
  };
}

export async function resetContext(
  sessionId: string,
  fetchImpl: typeof fetch = fetch,
): Promise<RosterClientResult<void>> {
  const res = await requestJson(
    SESSIONS_PATH + '/' + encodeURIComponent(sessionId) + '/reset-context',
    { method: 'POST', body: '{}' },
    fetchImpl,
  );
  return res.ok ? { ok: true, data: undefined } : res;
}

export async function retireSession(
  sessionId: string,
  fetchImpl: typeof fetch = fetch,
): Promise<RosterClientResult<void>> {
  const res = await requestJson(
    SESSIONS_PATH + '/' + encodeURIComponent(sessionId) + '/retire',
    { method: 'POST', body: '{}' },
    fetchImpl,
  );
  return res.ok ? { ok: true, data: undefined } : res;
}

type ArchiveListener = (sessionId: string, archived: boolean) => void;
const archiveListeners = new Set<ArchiveListener>();

export function onArchiveChange(listener: ArchiveListener) {
  archiveListeners.add(listener);
  return () => { archiveListeners.delete(listener); };
}

export function archiveSession(sessionId: string, fetchImpl: typeof fetch = fetch) {
  return setArchived(sessionId, true, fetchImpl);
}

export function unarchiveSession(sessionId: string, fetchImpl: typeof fetch = fetch) {
  return setArchived(sessionId, false, fetchImpl);
}

async function setArchived(sessionId: string, archived: boolean, fetchImpl: typeof fetch): Promise<RosterClientResult<void>> {
  const res = await requestJson(
    SESSIONS_PATH + '/' + encodeURIComponent(sessionId) + (archived ? '/archive' : '/unarchive'),
    { method: 'POST', body: '{}' },
    fetchImpl,
  );
  if (res.ok) archiveListeners.forEach(notify => notify(sessionId, archived));
  return res.ok ? { ok: true, data: undefined } : res;
}
