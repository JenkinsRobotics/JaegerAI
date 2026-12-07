// The app's engine, reached through the screen's own server (interfaces/screen/serve.py answers these routes).
import type { AgentEvent } from './chat.ts';

export type Tab = { name: string; url: string };
export type Config = { name: string; title: string; stage: string | null; tabs: Tab[]; suggestions: string[]; voice?: boolean; new_conversation?: boolean };
export type Health = { ready?: boolean; brain?: string; voice?: string | null; hearing?: string; ears?: boolean; why?: string };

export const loadConfig = (): Promise<Config> => fetch('ui/config').then(r => r.json());
export const health = (): Promise<Health | null> => fetch('health').then(r => (r.ok ? r.json() : null), () => null);

/** Every event the agent sends from now on; returns a function that stops listening. */
export function listen(on: (e: AgentEvent) => void): () => void {
  const es = new EventSource('agent/events');
  const closeEs = () => es.close();
  window.addEventListener('pagehide', closeEs);
  window.addEventListener('beforeunload', closeEs);
  es.onmessage = m => { try { on(JSON.parse(m.data)); } catch { /* a keep-alive or a line that is not JSON */ } };
  return () => {
    window.removeEventListener('pagehide', closeEs);
    window.removeEventListener('beforeunload', closeEs);
    es.close();
  };
}

/** Typed words for the agent. `who` is what the stage says about itself (Jaeger Avatar: the pack on stage). */
export const say = (text: string, who: object): Promise<boolean> =>
  fetch('agent/text', { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-Jaeger-Request': '1' }, body: JSON.stringify({ text, ...who }) }).then(r => r.ok, () => false);

export const interrupt = (who: object) =>
  fetch('agent/interrupt', { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-Jaeger-Request': '1' }, body: JSON.stringify(who) }).catch(() => undefined);
