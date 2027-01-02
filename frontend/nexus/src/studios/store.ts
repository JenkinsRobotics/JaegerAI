import { useSyncExternalStore } from 'react';
import { getStudios, type Snapshot, type Studio } from '../gateway/studios.ts';
import { running, studioItem } from './model.ts';

type State = Snapshot & { error?: string };
const empty: State = { studios: [], jobs: [], revision: '', older: '' };
let state = empty;
let controller: AbortController | undefined;
const listeners = new Set<() => void>();
function update(next: State) {
  if (JSON.stringify(next.studios) === JSON.stringify(state.studios)) next.studios = state.studios;
  state = next;
  listeners.forEach((fn) => fn());
}
let timer: ReturnType<typeof setTimeout> | undefined;
let loading = false;
let dirty = false;
function changed() {
  if (loading) {
    dirty = true;
    return;
  }
  clearTimeout(timer);
  timer = setTimeout(refreshStudios, 120);
}
export async function refreshStudios() {
  await load(false);
}
export async function loadOlder() {
  await load(true);
}
async function load(older: boolean) {
  if (!listeners.size || document.hidden) return;
  if (loading) {
    dirty = true;
    return;
  }
  clearTimeout(timer);
  loading = true;
  const current = (controller = new AbortController());
  try {
    const data = await getStudios(current.signal, older ? state.older : '');
    if (current.signal.aborted) return;
    const rows = older ? [...state.jobs, ...data.jobs] : [...data.jobs, ...state.jobs];
    const unique = new Map(rows.reverse().map((j) => [j.id, j]));
    data.jobs = Array.from(unique.values()).sort((a, b) => b.created - a.created);
    if (!older && state.jobs.length > 50) data.older = state.older;
    update(data);
    // A disconnected event stream should never strand a running job.
    if (data.jobs.some(running)) timer = setTimeout(refreshStudios, 10000);
  } catch (e) {
    if (!current.signal.aborted)
      update({
        ...(e instanceof DOMException && e.name === 'SecurityError' ? empty : state),
        error: e instanceof Error ? e.message : String(e),
      });
  } finally {
    loading = false;
    if (dirty) {
      dirty = false;
      changed();
    }
  }
}
function subscribe(listener: () => void) {
  listeners.add(listener);
  if (listeners.size === 1) {
    document.addEventListener('visibilitychange', refreshStudios);
    window.addEventListener('jaeger:studio-change', changed);
    window.addEventListener('focus', refreshStudios);
    void refreshStudios();
  }
  return () => {
    listeners.delete(listener);
    if (!listeners.size) {
      controller?.abort();
      clearTimeout(timer);
      window.removeEventListener('jaeger:studio-change', changed);
      document.removeEventListener('visibilitychange', refreshStudios);
      window.removeEventListener('focus', refreshStudios);
    }
  };
}
export const useStudios = () => useSyncExternalStore(subscribe, () => state);
export const useCatalog = () => useSyncExternalStore(subscribe, () => state.studios);
export const studioOpen = 'jaeger:studio-open';
export function openStudio(spec: Studio, project = '', label = spec.title) {
  window.dispatchEvent(new CustomEvent(studioOpen, { detail: studioItem(spec, project, label) }));
}
