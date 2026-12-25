// Do not import the owner gateway (or its discovery and storage) in this entry.
export type Thread = { sessionId: string; title: string; updatedAt: number };
export type Message = { role: 'assistant' | 'user'; content: string };
type Summary = { id: string; title: string; updated_at: number };
type Room = { username: string; memory: string; history: Message[] };
export type StandardSession = Awaited<ReturnType<typeof standardSession>>;
export class SessionExpired extends Error {}

async function post<T>(path: string, body: Record<string, string>, token?: string): Promise<T> {
  const headers = new Headers({ 'Content-Type': 'application/json' });
  if (token) headers.set('Authorization', `Bearer ${token}`);
  const response = await fetch(path, {
    method: 'POST', credentials: 'omit', mode: 'same-origin', redirect: 'error',
    cache: 'no-store', headers, body: JSON.stringify(body),
  });
  if (response.status === 401) {
    if (token) throw new SessionExpired('Session expired. Sign in again.');
    throw new Error('Check your username and password.');
  }
  if (response.status === 429) throw new Error('Busy or too many attempts. Try again later.');
  if (!response.ok) throw new Error('Could not complete the request. Try again.');
  return response.json();
}

export async function standardSession(username: string, password: string) {
  const result = await post<{ token: string; role: string }>('/login', { username, password });
  if (!result.token || result.role !== 'standard') throw new Error('Standard account required.');
  return authenticated(result.token);
}

function authenticated(token: string) {
  async function call<T>(path: string, body: Record<string, string> = {}) {
    if (!token) throw new SessionExpired('Sign in again.');
    try {
      return await post<T>(path, body, token);
    } catch (error) {
      if (error instanceof SessionExpired) token = '';
      throw error;
    }
  }
  return {
    async threads(): Promise<Thread[]> {
      const { threads } = await call<{ threads: Summary[] }>('/threads');
      return threads.map(({ id, title, updated_at }) => ({
        sessionId: id, title, updatedAt: updated_at * 1000,
      })).sort((a, b) => b.updatedAt - a.updatedAt);
    },
    async create() { return (await call<{ id: string }>('/new')).id; },
    state: (id: string) => call<Room>('/state', { id }),
    async send(id: string, message: string) {
      return (await call<{ history: Message[] }>('/chat', { id, message })).history;
    },
    memory: (memory: string) => call('/memory', { memory }),
    async password(password: string) {
      await call('/password', { password });
      token = '';
    },
    logout() {
      const request = call('/logout');
      token = '';
      return request;
    },
  };
}
