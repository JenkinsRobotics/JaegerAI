// Typed API adapter for /v1/agent-profiles/{id}/memory specialist memory notes.

export interface SpecialistMemoryNote {
  id: string;
  key?: string;
  category: string;
  content: string;
  tags: string[];
  source?: string;
  created_at?: number;
  updated_at?: number;
}

export interface SpecialistMemoryListResult {
  agent_id: string;
  specialist_id: string;
  notes: SpecialistMemoryNote[];
}

export interface AddSpecialistMemoryInput {
  content: string;
  key?: string;
  category?: string;
  tags?: string[];
}

async function memReq<T>(path: string, init?: RequestInit, fetchImpl: typeof fetch = fetch): Promise<T> {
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
    throw new Error(typeof body.error === 'string' ? body.error : 'Agent memory request failed (' + res.status + ')');
  }
  return body as T;
}

export async function getAgentMemory(
  agentId: string,
  opts?: { q?: string; category?: string; limit?: number; fetchImpl?: typeof fetch },
): Promise<SpecialistMemoryListResult> {
  const params = new URLSearchParams();
  if (opts?.q) params.set('q', opts.q);
  if (opts?.category) params.set('category', opts.category);
  if (opts?.limit) params.set('limit', String(opts.limit));
  const qs = params.toString() ? '?' + params.toString() : '';
  const data = await memReq<{
    agent_id?: string;
    specialist_id?: string;
    notes?: SpecialistMemoryNote[];
  }>('/v1/agent-profiles/' + encodeURIComponent(agentId) + '/memory' + qs, { method: 'GET' }, opts?.fetchImpl);
  return {
    agent_id: data.agent_id ?? agentId,
    specialist_id: data.specialist_id ?? agentId,
    notes: Array.isArray(data.notes) ? data.notes : [],
  };
}

export async function addAgentMemoryNote(
  agentId: string,
  input: AddSpecialistMemoryInput,
  fetchImpl?: typeof fetch,
): Promise<SpecialistMemoryNote> {
  const data = await memReq<{ note: SpecialistMemoryNote }>(
    '/v1/agent-profiles/' + encodeURIComponent(agentId) + '/memory',
    { method: 'POST', body: JSON.stringify(input) },
    fetchImpl,
  );
  return data.note;
}

export async function deleteAgentMemoryNote(
  agentId: string,
  noteId: string,
  fetchImpl?: typeof fetch,
): Promise<{ deleted: string }> {
  return memReq<{ deleted: string }>(
    '/v1/agent-profiles/' + encodeURIComponent(agentId) + '/memory/' + encodeURIComponent(noteId),
    { method: 'DELETE' },
    fetchImpl,
  );
}
