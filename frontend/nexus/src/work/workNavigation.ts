// Sections are places to browse. Only identified records can become tabs.
import type { WorkSection } from '../registry/sections.ts';
export type { WorkSection } from '../registry/sections.ts';
export { workSectionFromHash } from '../registry/sections.ts';

const owner = {
  asset: 'library', page: 'library', task: 'board', project: 'projects',
  studio: 'studios', plan: 'live', routine: 'routines',
} as const satisfies Record<string, WorkSection>;

export type WorkItem = { id: string; label: string } & (
  | { kind: 'asset'; sessionId: string }
  | { kind: 'studio'; project: string }
  | { kind: Exclude<keyof typeof owner, 'asset' | 'studio'> }
);

export type Workspace = {
  section: WorkSection;
  items: readonly WorkItem[];
  active: string | null;
};

export const emptyWorkspace: Workspace = { section: 'board', items: [], active: null };

export function assetKey(item: { id: string; sessionId: string }) {
  return JSON.stringify(['asset', item.sessionId, item.id]);
}

export function workKey(item: WorkItem) {
  if (item.kind === 'studio') return JSON.stringify(['studio', item.id, item.project]);
  return item.kind === 'asset' ? assetKey(item) : JSON.stringify([item.kind, item.id]);
}

export function browse(state: Workspace, section: WorkSection): Workspace {
  return { ...state, section, active: null };
}

export function openWork(state: Workspace, item: WorkItem): Workspace {
  if (!item.id) return state;
  const active = workKey(item);
  const items = [...state.items];
  const index = items.findIndex(row => workKey(row) === active);
  if (index < 0) items.push(item);
  else items[index] = item;
  return { items, active, section: owner[item.kind] };
}

export function closeWork(state: Workspace, key: string): Workspace {
  const index = state.items.findIndex(item => workKey(item) === key);
  if (index === -1) return state;
  const items = state.items.filter(item => workKey(item) !== key);
  if (key !== state.active) return { ...state, items };
  const next = items[index] ?? items[index - 1];
  return next
    ? { items, active: workKey(next), section: owner[next.kind] }
    : { items, active: null, section: state.section };
}
