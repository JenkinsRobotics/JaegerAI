// Sections are places to browse. Only identified records can become tabs.
export const workSections = {
  artifacts: 'Overview',
  library: 'Library',
  plans: 'Plans',
  board: 'Board',
  live: 'Live runs',
  jobs: 'Jobs & review',
  autonomy: 'Autonomy & grants',
  routines: 'Routines',
  inbox: 'Inbox',
  activity: 'Activity',
} as const;

export type WorkSection = keyof typeof workSections;

const owner = {
  asset: 'library', page: 'library', task: 'board', project: 'plans',
  plan: 'live', routine: 'routines',
} as const satisfies Record<string, WorkSection>;

export type WorkItem = { id: string; label: string } & (
  | { kind: 'asset'; sessionId: string }
  | { kind: Exclude<keyof typeof owner, 'asset'> }
);

export type Workspace = {
  section: WorkSection;
  items: readonly WorkItem[];
  active: string | null;
};

export const emptyWorkspace: Workspace = { section: 'artifacts', items: [], active: null };

export function workSectionFromHash(hash: string): WorkSection | undefined {
  const id = hash.match(/^#\/work\/([^/]+)$/)?.[1];
  return id && Object.hasOwn(workSections, id) ? id as WorkSection : undefined;
}

export function assetKey(item: { id: string; sessionId: string }) {
  return JSON.stringify(['asset', item.sessionId, item.id]);
}

export function workKey(item: WorkItem) {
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
