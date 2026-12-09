// One way to call the app's own server, for every page: JSON in, JSON out, and a refusal as the sentence the app gave.
export class Refused extends Error {}

export async function call<T>(path: string, body?: object, signal?: AbortSignal): Promise<T> {
  let reply: Response;
  try {
    const init = body === undefined ? { signal } : {
      signal, method: 'POST', headers: { 'Content-Type': 'application/json', 'X-Jaeger-Request': '1' }, body: JSON.stringify(body),
    };
    reply = await fetch(path, init);
  }
  catch { throw new Refused('Jaeger AI is not answering.'); }
  const data = await reply.json().catch(() => ({}));
  if (!reply.ok) throw new Refused(data.error ?? `The app answered ${reply.status}.`);
  return data as T;
}
export const said = (e: unknown) => (e instanceof Error ? e.message : String(e));
