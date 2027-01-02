export interface Field {
  name: string;
  label: string;
  kind: 'string' | 'number' | 'integer' | 'boolean' | 'array';
  required: boolean;
  multiline: boolean;
  choices: string[];
  hint: string;
  minimum?: number;
  maximum?: number;
  minLength?: number;
  maxLength?: number;
}
export interface Studio {
  id: string;
  plugin: string;
  title: string;
  action: string;
  description: string;
  fields: Field[];
}
export interface Job {
  id: string;
  project: string;
  studio: string;
  plugin: string;
  label: string;
  title: string;
  session: string;
  created: number;
  status: 'running' | 'stopping' | 'cancelled' | 'completed' | 'interrupted' | 'failed';
  message: string;
  file: string;
  result: string;
  inputs: Record<string, unknown>;
}
export interface Snapshot {
  studios: Studio[];
  jobs: Job[];
  revision: string;
  older: string;
}
async function request<T>(method: 'GET' | 'POST', path: string, signal?: AbortSignal, body?: object): Promise<T> {
  const res = await fetch(path, {
    method,
    signal,
    cache: 'no-store',
    credentials: 'same-origin',
    redirect: 'error',
    ...(body
      ? { headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) }
      : {}),
  });
  const data = await res.json().catch(() => null);
  if (res.status === 401 || res.status === 403)
    throw new DOMException('Studios require local owner access.', 'SecurityError');
  if (!res.ok || !data)
    throw Error(
      data?.error ||
        (res.status === 403 ? 'Studios require local owner access.' : 'Cannot reach the Studio service.'),
    );
  return data as T;
}
export async function getStudios(signal: AbortSignal, before = '') {
  const data = await request<Snapshot>(
    'GET',
    before ? `/v1/studios?before=${encodeURIComponent(before)}` : '/v1/studios',
    signal,
  );
  if (!Array.isArray(data.studios) || !Array.isArray(data.jobs) || !data.revision)
    throw Error('Invalid Studio response.');
  return data;
}
export const startJob = (studio: string, args: Record<string, unknown>, session: string, project: string) =>
  request<{ job: Job }>('POST', '/v1/studios/jobs', undefined, { studio, arguments: args, session, project });
export const cancelJob = (id: string) =>
  request('POST', '/v1/studios/cancel/' + encodeURIComponent(id), undefined, {});
export const studioFile = (id: string) => '/v1/studios/files/' + encodeURIComponent(id);
