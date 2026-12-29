// Genuine Recursive Split-Tree Workbench Model
// Every layout (Default, Basic, Focus, Terminal deck, Quad, custom grids, and live drags)
// is represented as a single recursive WorkbenchNode tree with zero hardcoded slot hacks.
// Includes idempotent migration from legacy nexus.layout.v1 while preserving v1 for rollback.

import { PANEL_BY_ID, isValidPanelId, type PanelId } from '../registry/panels.ts';

export type WorkbenchMode = 'simple' | 'advanced';
export type SplitDirection = 'horizontal' | 'vertical';
export type DropZone = 'center' | 'left' | 'right' | 'top' | 'bottom';
export type BuiltinTemplateId = 'default' | 'basic' | 'focus' | 'terminal-deck' | 'quad';
export type WorkbenchTemplateId = BuiltinTemplateId | `custom:${string}`;

export type PanelInstance = {
  instanceId: string;
  panelId: PanelId | string;
  unavailable?: boolean;
};

export type WorkbenchGroupNode = {
  kind: 'group';
  id: string;
  tabs: PanelInstance[];
  activeTabId: string;
  collapsed?: boolean;
};

export type WorkbenchSplitNode = {
  kind: 'split';
  id: string;
  direction: SplitDirection;
  ratio: number;
  first: WorkbenchNode;
  second: WorkbenchNode;
};

export type WorkbenchNode = WorkbenchSplitNode | WorkbenchGroupNode;

export type WorkbenchTemplate = {
  id: WorkbenchTemplateId;
  name: string;
  builtin: boolean;
  root: WorkbenchNode;
};

export type WorkbenchState = {
  version: 2;
  mode: WorkbenchMode;
  templateId: WorkbenchTemplateId;
  root: WorkbenchNode;
  customTemplates: WorkbenchTemplate[];
};

export type StorageLike = {
  getItem(key: string): string | null;
  setItem(key: string, value: string): void;
};

export const WORKBENCH_STORAGE_KEY = 'jaeger.workbench.v2';
export const LEGACY_LAYOUT_STORAGE_KEY = 'nexus.layout.v1';

const MIN_RATIO = 0.15;
const MAX_RATIO = 0.85;

function clampRatio(r: number): number {
  if (!Number.isFinite(r)) return 0.5;
  return Math.max(MIN_RATIO, Math.min(MAX_RATIO, Math.round(r * 1000) / 1000));
}

export function makePanel(panelId: PanelId | string, instanceId?: string): PanelInstance {
  const valid = isValidPanelId(panelId);
  return {
    instanceId: instanceId ?? `p:${panelId}`,
    panelId,
    ...(valid ? {} : { unavailable: true }),
  };
}

export function makeGroup(id: string, panelIds: (PanelId | string)[], activePanelId?: PanelId | string): WorkbenchGroupNode {
  const tabs = panelIds.map((p) => makePanel(p, `${id}:${p}`));
  const active = activePanelId ? tabs.find((t) => t.panelId === activePanelId) : tabs[0];
  return {
    kind: 'group',
    id,
    tabs,
    activeTabId: (active ?? tabs[0])?.instanceId ?? '',
  };
}

export function makeSplit(
  id: string,
  direction: SplitDirection,
  ratio: number,
  first: WorkbenchNode,
  second: WorkbenchNode,
): WorkbenchSplitNode {
  return { kind: 'split', id, direction, ratio: clampRatio(ratio), first, second };
}

export function cloneTree(node: WorkbenchNode): WorkbenchNode {
  if (node.kind === 'group') {
    return {
      ...node,
      tabs: node.tabs.map((t) => ({ ...t })),
    };
  }
  return {
    ...node,
    first: cloneTree(node.first),
    second: cloneTree(node.second),
  };
}

/** Built-in Hermes templates — pure configurations of the same recursive workbench engine. */
export const BUILTIN_TEMPLATES: readonly WorkbenchTemplate[] = [
  {
    id: 'default',
    name: 'Default',
    builtin: true,
    root: makeSplit(
      'split-root',
      'horizontal',
      0.73,
      makeGroup('group-main', ['chat']),
      makeSplit(
        'split-right',
        'vertical',
        0.62,
        makeGroup('group-right', ['overview', 'review', 'files'], 'overview'),
        makeGroup('group-bottom', ['terminal']),
      ),
    ),
  },
  {
    id: 'basic',
    name: 'Basic',
    builtin: true,
    root: makeGroup('group-main', ['chat']),
  },
  {
    id: 'focus',
    name: 'Focus',
    builtin: true,
    root: makeGroup('group-main', ['chat']),
  },
  {
    id: 'terminal-deck',
    name: 'Terminal deck',
    builtin: true,
    root: makeSplit(
      'split-deck',
      'vertical',
      0.72,
      makeGroup('group-main', ['chat']),
      makeGroup('group-bottom', ['terminal']),
    ),
  },
  {
    id: 'quad',
    name: 'Quad',
    builtin: true,
    root: makeSplit(
      'split-quad-v',
      'vertical',
      0.7,
      makeGroup('group-main', ['chat']),
      makeSplit(
        'split-quad-b',
        'horizontal',
        0.56,
        makeGroup('group-bottom-left', ['terminal']),
        makeGroup('group-bottom-right', ['review']),
      ),
    ),
  },
];

export function defaultWorkbenchState(): WorkbenchState {
  const def = BUILTIN_TEMPLATES[0];
  return {
    version: 2,
    mode: 'simple',
    templateId: 'default',
    root: cloneTree(def.root),
    customTemplates: [],
  };
}

// --- Tree inspection helpers ---

export function listGroups(node: WorkbenchNode, out: WorkbenchGroupNode[] = []): WorkbenchGroupNode[] {
  if (node.kind === 'group') {
    out.push(node);
  } else {
    listGroups(node.first, out);
    listGroups(node.second, out);
  }
  return out;
}

export function findGroup(node: WorkbenchNode, groupId: string): WorkbenchGroupNode | null {
  if (node.kind === 'group') return node.id === groupId ? node : null;
  return findGroup(node.first, groupId) ?? findGroup(node.second, groupId);
}

export function findPrimaryGroup(node: WorkbenchNode): WorkbenchGroupNode | null {
  const groups = listGroups(node);
  return groups.find((g) => g.tabs.some((t) => t.panelId === 'chat')) ?? groups[0] ?? null;
}

export function containsPanel(node: WorkbenchNode, panelId: PanelId | string): boolean {
  return listGroups(node).some((g) => g.tabs.some((t) => t.panelId === panelId));
}

export function findGroupWithPanel(node: WorkbenchNode, panelId: PanelId | string): WorkbenchGroupNode | null {
  return listGroups(node).find((g) => g.tabs.some((t) => t.panelId === panelId)) ?? null;
}

function nextUniqueId(node: WorkbenchNode, prefix: string): string {
  const used = new Set<string>();
  const walk = (n: WorkbenchNode) => {
    used.add(n.id);
    if (n.kind === 'split') {
      walk(n.first);
      walk(n.second);
    }
  };
  walk(node);
  for (let i = 1; i < 10_000; i++) {
    const candidate = `${prefix}-${i}`;
    if (!used.has(candidate)) return candidate;
  }
  return `${prefix}-${Date.now().toString(36)}`;
}

/**
 * Normalizes any parsed or edited tree:
 * - Removes empty groups (lifting sibling up the split)
 * - Guarantees the primary 'chat' panel is always present and cannot be evicted
 * - Ensures every group's activeTabId points to an existing tab
 */
export function normalizeTree(node: WorkbenchNode): WorkbenchNode {
  const pruned = pruneEmpty(node);
  const root = pruned ?? makeGroup('group-main', ['chat']);
  if (!containsPanel(root, 'chat')) {
    const firstGroup = listGroups(root)[0];
    if (firstGroup) {
      const chatTab = makePanel('chat', `${firstGroup.id}:chat`);
      return mapGroup(root, firstGroup.id, (g) => ({
        ...g,
        tabs: [chatTab, ...g.tabs],
        activeTabId: g.activeTabId || chatTab.instanceId,
      }));
    }
    return makeGroup('group-main', ['chat']);
  }
  return fixActiveTabs(root);
}

function pruneEmpty(node: WorkbenchNode): WorkbenchNode | null {
  if (node.kind === 'group') {
    return node.tabs.length > 0 ? node : null;
  }
  const first = pruneEmpty(node.first);
  const second = pruneEmpty(node.second);
  if (!first && !second) return null;
  if (!first) return second;
  if (!second) return first;
  return { ...node, ratio: clampRatio(node.ratio), first, second };
}

function fixActiveTabs(node: WorkbenchNode): WorkbenchNode {
  if (node.kind === 'group') {
    const hasActive = node.tabs.some((t) => t.instanceId === node.activeTabId);
    const activeTabId = hasActive ? node.activeTabId : (node.tabs[0]?.instanceId ?? '');
    return activeTabId === node.activeTabId ? node : { ...node, activeTabId };
  }
  return { ...node, first: fixActiveTabs(node.first), second: fixActiveTabs(node.second) };
}

function mapGroup(
  node: WorkbenchNode,
  groupId: string,
  fn: (g: WorkbenchGroupNode) => WorkbenchNode,
): WorkbenchNode {
  if (node.kind === 'group') {
    return node.id === groupId ? fn(node) : node;
  }
  return {
    ...node,
    first: mapGroup(node.first, groupId, fn),
    second: mapGroup(node.second, groupId, fn),
  };
}

function mapSplit(
  node: WorkbenchNode,
  splitId: string,
  fn: (s: WorkbenchSplitNode) => WorkbenchSplitNode,
): WorkbenchNode {
  if (node.kind === 'group') return node;
  const updated = node.id === splitId ? fn(node) : node;
  return {
    ...updated,
    first: mapSplit(updated.first, splitId, fn),
    second: mapSplit(updated.second, splitId, fn),
  };
}

// --- Tree mutations (all immutable) ---

export function setMode(state: WorkbenchState, mode: WorkbenchMode): WorkbenchState {
  return { ...state, mode };
}

export function findTemplate(state: WorkbenchState, id: WorkbenchTemplateId): WorkbenchTemplate | undefined {
  return [...BUILTIN_TEMPLATES, ...state.customTemplates].find((t) => t.id === id);
}

export function applyTemplate(state: WorkbenchState, id: WorkbenchTemplateId): WorkbenchState {
  const tpl = findTemplate(state, id);
  if (!tpl) return state;
  return {
    ...state,
    mode: 'advanced',
    templateId: tpl.id,
    root: normalizeTree(cloneTree(tpl.root)),
  };
}

export function findGroupWithInstance(node: WorkbenchNode, instanceId: string): WorkbenchGroupNode | null {
  return listGroups(node).find((g) => g.tabs.some((t) => t.instanceId === instanceId)) ?? null;
}

export function selectTab(state: WorkbenchState, groupId: string, instanceId: string): WorkbenchState {
  const group = findGroup(state.root, groupId) ?? findGroupWithInstance(state.root, instanceId);
  if (!group || !group.tabs.some((t) => t.instanceId === instanceId)) return state;
  return {
    ...state,
    root: mapGroup(state.root, group.id, (g) => ({ ...g, activeTabId: instanceId, collapsed: false })),
  };
}

export function openPanelInGroup(
  state: WorkbenchState,
  groupId: string,
  panelId: PanelId,
): WorkbenchState {
  const group = findGroup(state.root, groupId);
  if (!group) {
    if (groupId === 'group-responsive-secondary') return openPanelInSideGroup(state, panelId);
    return state;
  }
  const existing = group.tabs.find((t) => t.panelId === panelId);
  if (existing) {
    return selectTab({ ...state, mode: 'advanced' }, groupId, existing.instanceId);
  }
  const instance = makePanel(panelId, `${groupId}:${panelId}:${Date.now().toString(36)}`);
  const root = mapGroup(state.root, groupId, (g) => ({
    ...g,
    tabs: [...g.tabs, instance],
    activeTabId: instance.instanceId,
    collapsed: false,
  }));
  return { ...state, mode: 'advanced', root: normalizeTree(root) };
}

/** Opens a panel in the first non-primary group, or splits the primary group horizontally if none exists. */
export function openPanelInSideGroup(state: WorkbenchState, panelId: PanelId): WorkbenchState {
  const existingGroup = findGroupWithPanel(state.root, panelId);
  if (existingGroup) {
    const inst = existingGroup.tabs.find((t) => t.panelId === panelId)!;
    return selectTab({ ...state, mode: 'advanced' }, existingGroup.id, inst.instanceId);
  }
  const primary = findPrimaryGroup(state.root);
  const secondary = listGroups(state.root).find((g) => g.id !== primary?.id);
  if (secondary) {
    return openPanelInGroup(state, secondary.id, panelId);
  }
  const newGroupId = nextUniqueId(state.root, 'group');
  const splitId = nextUniqueId(state.root, 'split');
  const newGroup = makeGroup(newGroupId, [panelId]);
  const root = makeSplit(splitId, 'horizontal', 0.58, state.root, newGroup);
  return { ...state, mode: 'advanced', root: normalizeTree(root) };
}

export function closeTab(state: WorkbenchState, groupId: string, instanceId: string): WorkbenchState {
  const group = findGroup(state.root, groupId) ?? findGroupWithInstance(state.root, instanceId);
  if (!group) return state;
  const target = group.tabs.find((t) => t.instanceId === instanceId);
  if (!target) return state;
  // Protect the primary chat panel from accidental eviction.
  if (target.panelId === 'chat') return state;

  const root = mapGroup(state.root, group.id, (g) => {
    const remaining = g.tabs.filter((t) => t.instanceId !== instanceId);
    const nextActive = g.activeTabId === instanceId ? (remaining[remaining.length - 1]?.instanceId ?? '') : g.activeTabId;
    return { ...g, tabs: remaining, activeTabId: nextActive };
  });
  return { ...state, root: normalizeTree(root) };
}

export function reorderTabInGroup(
  state: WorkbenchState,
  groupId: string,
  fromIndex: number,
  toIndex: number,
): WorkbenchState {
  const group = findGroup(state.root, groupId);
  if (!group) return state;
  if (fromIndex === toIndex || fromIndex < 0 || toIndex < 0 || fromIndex >= group.tabs.length || toIndex >= group.tabs.length) {
    return state;
  }
  const root = mapGroup(state.root, groupId, (g) => {
    const tabs = [...g.tabs];
    const [moved] = tabs.splice(fromIndex, 1);
    tabs.splice(toIndex, 0, moved);
    return { ...g, tabs };
  });
  return { ...state, root };
}

/**
 * Moves a panel instance from sourceGroupId into targetGroupId (dropZone === 'center')
 * or splits targetGroupId along an edge ('left' | 'right' | 'top' | 'bottom').
 * Protects 'chat' from being lost; allows moving 'chat' to another group cleanly.
 */
export function moveTabToGroup(
  state: WorkbenchState,
  sourceGroupId: string,
  instanceId: string,
  targetGroupId: string,
  dropZone: DropZone = 'center',
): WorkbenchState {
  const src = findGroup(state.root, sourceGroupId) ?? findGroupWithInstance(state.root, instanceId);
  const primary = findPrimaryGroup(state.root);
  const fallbackSecondary = listGroups(state.root).find((g) => g.id !== primary?.id) ?? primary;
  const dst = findGroup(state.root, targetGroupId) ?? (targetGroupId === 'group-responsive-secondary' ? fallbackSecondary : null);
  if (!src || !dst) return state;
  const tab = src.tabs.find((t) => t.instanceId === instanceId);
  if (!tab) return state;
  if (src.id === dst.id && dropZone === 'center') return state;
  if (src.id === dst.id && src.tabs.length <= 1) return state;

  // Step 1: remove tab from source group
  let nextRoot = mapGroup(state.root, src.id, (g) => {
    const remaining = g.tabs.filter((t) => t.instanceId !== instanceId);
    const activeTabId = g.activeTabId === instanceId ? (remaining[0]?.instanceId ?? '') : g.activeTabId;
    return { ...g, tabs: remaining, activeTabId };
  });

  // Step 2: insert tab into target group or split target group
  if (dropZone === 'center') {
    nextRoot = mapGroup(nextRoot, dst.id, (g) => {
      const existing = g.tabs.find((t) => t.panelId === tab.panelId);
      if (existing) return { ...g, activeTabId: existing.instanceId, collapsed: false };
      return { ...g, tabs: [...g.tabs, tab], activeTabId: tab.instanceId, collapsed: false };
    });
  } else {
    const newGroupId = nextUniqueId(nextRoot, 'group');
    const splitId = nextUniqueId(nextRoot, 'split');
    const created: WorkbenchGroupNode = {
      kind: 'group',
      id: newGroupId,
      tabs: [tab],
      activeTabId: tab.instanceId,
    };
    const direction: SplitDirection = dropZone === 'left' || dropZone === 'right' ? 'horizontal' : 'vertical';
    const firstBefore = dropZone === 'left' || dropZone === 'top';
    nextRoot = mapGroup(nextRoot, dst.id, (g) =>
      makeSplit(splitId, direction, firstBefore ? 0.35 : 0.65, firstBefore ? created : g, firstBefore ? g : created),
    );
  }

  return { ...state, mode: 'advanced', root: normalizeTree(nextRoot) };
}

export function splitGroupWithPanel(
  state: WorkbenchState,
  targetGroupId: string,
  panelId: PanelId,
  direction: SplitDirection,
): WorkbenchState {
  const primary = findPrimaryGroup(state.root);
  const fallbackSecondary = listGroups(state.root).find((g) => g.id !== primary?.id) ?? primary;
  const dst = findGroup(state.root, targetGroupId) ?? (targetGroupId === 'group-responsive-secondary' ? fallbackSecondary : null);
  if (!dst) return state;
  const newGroupId = nextUniqueId(state.root, 'group');
  const splitId = nextUniqueId(state.root, 'split');
  const created = makeGroup(newGroupId, [panelId]);
  const nextRoot = mapGroup(state.root, dst.id, (g) =>
    makeSplit(splitId, direction, direction === 'horizontal' ? 0.6 : 0.68, g, created),
  );
  return { ...state, mode: 'advanced', root: normalizeTree(nextRoot) };
}

export function resizeSplit(state: WorkbenchState, splitId: string, ratio: number): WorkbenchState {
  return {
    ...state,
    root: mapSplit(state.root, splitId, (s) => ({ ...s, ratio: clampRatio(ratio) })),
  };
}

export function toggleGroupCollapsed(state: WorkbenchState, groupId: string): WorkbenchState {
  const g = findGroup(state.root, groupId);
  if (!g || g.tabs.some((t) => t.panelId === 'chat')) return state;
  return {
    ...state,
    root: mapGroup(state.root, groupId, (node) => ({ ...node, collapsed: !node.collapsed })),
  };
}

/**
 * Toggles the right-hand side panel cleanly (matching Hermes & Codex):
 * - In Simple mode, switches to a clean 2-column Chat + Overview view (without clobbering Advanced tree).
 * - In Advanced mode, toggles secondary side panel visibility cleanly.
 */
export function toggleRightPanel(state: WorkbenchState): WorkbenchState {
  const groups = listGroups(state.root);
  const primary = findPrimaryGroup(state.root);
  const nonPrimary = groups.filter((g) => g.id !== primary?.id);
  if (state.mode === 'simple') {
    if (nonPrimary.length > 0) {
      return { ...state, mode: 'advanced' };
    }
    return openPanelInSideGroup(state, 'overview');
  }
  if (nonPrimary.length > 0) {
    // Collapse back to primary chat cleanly
    return { ...state, mode: 'simple' };
  }
  return openPanelInSideGroup(state, 'overview');
}

export function toggleTerminalPanel(state: WorkbenchState): WorkbenchState {
  const existing = findGroupWithPanel(state.root, 'terminal');
  if (existing && state.mode === 'advanced') {
    const inst = existing.tabs.find((t) => t.panelId === 'terminal')!;
    return closeTab(state, existing.id, inst.instanceId);
  }
  if (existing && state.mode === 'simple') {
    const inst = existing.tabs.find((t) => t.panelId === 'terminal')!;
    return selectTab({ ...state, mode: 'advanced' }, existing.id, inst.instanceId);
  }
  const splitId = nextUniqueId(state.root, 'split');
  const groupId = nextUniqueId(state.root, 'group');
  const nextRoot = makeSplit(splitId, 'vertical', 0.72, state.root, makeGroup(groupId, ['terminal']));
  return { ...state, mode: 'advanced', root: normalizeTree(nextRoot) };
}

// --- Custom templates ---

function normalizeTemplateName(name: string): string {
  return name.trim().slice(0, 40).trimEnd().replace(/\s+/g, ' ').toLowerCase();
}

export function findCustomByName(state: WorkbenchState, name: string): WorkbenchTemplate | undefined {
  const key = normalizeTemplateName(name);
  return state.customTemplates.find((t) => normalizeTemplateName(t.name) === key);
}

export function saveCustomTemplate(state: WorkbenchState, name: string, now = Date.now()): WorkbenchState {
  const clean = name.trim().slice(0, 40);
  if (!clean) return state;
  const existing = findCustomByName(state, clean);
  let id: WorkbenchTemplateId = existing?.id ?? `custom:${now.toString(36)}`;
  if (!existing) {
    const used = new Set(state.customTemplates.map((t) => t.id));
    for (let suffix = 1; used.has(id); suffix++) {
      id = `custom:${now.toString(36)}-${suffix}`;
    }
  }
  const tpl: WorkbenchTemplate = {
    id,
    name: clean,
    builtin: false,
    root: normalizeTree(cloneTree(state.root)),
  };
  const customTemplates = existing
    ? state.customTemplates.map((item) => (item.id === existing.id ? tpl : item))
    : [...state.customTemplates, tpl];
  return { ...state, templateId: id, customTemplates };
}

export function renameCustomTemplate(state: WorkbenchState, id: WorkbenchTemplateId, nextName: string): WorkbenchState {
  const clean = nextName.trim().slice(0, 40);
  if (!clean) return state;
  if (!state.customTemplates.some((t) => t.id === id)) return state;
  return {
    ...state,
    customTemplates: state.customTemplates.map((t) => (t.id === id ? { ...t, name: clean } : t)),
  };
}

export function deleteCustomTemplate(state: WorkbenchState, id: WorkbenchTemplateId): WorkbenchState {
  if (!state.customTemplates.some((t) => t.id === id)) return state;
  const customTemplates = state.customTemplates.filter((t) => t.id !== id);
  if (state.templateId === id) {
    const def = BUILTIN_TEMPLATES[0];
    return {
      ...state,
      templateId: 'default',
      root: cloneTree(def.root),
      customTemplates,
    };
  }
  return { ...state, customTemplates };
}

export function resetWorkbench(state: WorkbenchState): WorkbenchState {
  const def = BUILTIN_TEMPLATES[0];
  return {
    ...state,
    templateId: 'default',
    root: cloneTree(def.root),
  };
}

// --- Responsive Constraint Resolution (non-destructive render projection) ---

function minWidthForNode(node: WorkbenchNode): number {
  if (node.kind === 'group') {
    if (node.collapsed) return 44;
    let maxMin = 280;
    for (const t of node.tabs) {
      const def = isValidPanelId(t.panelId) ? PANEL_BY_ID[t.panelId] : undefined;
      if (def && def.minWidthPx > maxMin) maxMin = def.minWidthPx;
    }
    return maxMin;
  }
  if (node.direction === 'horizontal') {
    return minWidthForNode(node.first) + minWidthForNode(node.second);
  }
  return Math.max(minWidthForNode(node.first), minWidthForNode(node.second));
}

function minHeightForNode(node: WorkbenchNode): number {
  if (node.kind === 'group') {
    let maxMin = 160;
    for (const t of node.tabs) {
      const def = isValidPanelId(t.panelId) ? PANEL_BY_ID[t.panelId] : undefined;
      if (def && def.minHeightPx > maxMin) maxMin = def.minHeightPx;
    }
    return maxMin;
  }
  if (node.direction === 'vertical') {
    return minHeightForNode(node.first) + minHeightForNode(node.second);
  }
  return Math.max(minHeightForNode(node.first), minHeightForNode(node.second));
}

/**
 * Computes a container-aware render tree WITHOUT mutating the user's persisted WorkbenchState.
 * - Simple mode always projects ONLY the primary chat group.
 * - Narrow containers consolidate secondary groups into a single tabbed group beside or over Chat
 *   so no panel is ever forced below its readable minimum width.
 */
export function resolveResponsiveTree(
  state: WorkbenchState,
  containerWidth: number,
  containerHeight: number,
  responsiveActiveTabId?: string,
  responsiveRatio?: number,
): WorkbenchNode {
  const primary = findPrimaryGroup(state.root) ?? makeGroup('group-main', ['chat']);
  if (state.mode === 'simple') {
    return {
      ...primary,
      tabs: primary.tabs.filter((t) => t.panelId === 'chat'),
      activeTabId: primary.tabs.find((t) => t.panelId === 'chat')?.instanceId ?? primary.activeTabId,
    };
  }
  if (containerWidth <= 0 || containerHeight <= 0) {
    return state.root;
  }
  const root = state.root;
  if (root.kind === 'group') return root;
  // A saved inspector below Chat is a sidebar, not an intentional terminal/log split.
  const stackedInspector = root.direction === 'vertical' && containsPanel(root.first, 'chat') &&
    listGroups(root.second).some(g => g.tabs.some(t => t.panelId !== 'terminal' && t.panelId !== 'logs'));
  const fits = root.direction === 'horizontal'
    ? root.ratio * containerWidth >= minWidthForNode(root.first) &&
      (1 - root.ratio) * containerWidth >= minWidthForNode(root.second) + 5
    : minWidthForNode(root) <= containerWidth;
  const tooCramped = listGroups(root).length > 2 && containerWidth < 900;
  if (!stackedInspector && !tooCramped && fits && minHeightForNode(root) <= containerHeight) return root;

  // Otherwise consolidate all secondary tabs cleanly into one secondary group without losing tabs.
  const allGroups = listGroups(state.root);
  const secondaryTabs: PanelInstance[] = [];
  let activeSecondaryId = '';
  for (const g of allGroups) {
    for (const t of g.tabs) {
      if (t.panelId === 'chat') continue;
      if (!secondaryTabs.some((x) => x.panelId === t.panelId)) {
        secondaryTabs.push(t);
        if (!activeSecondaryId && g.activeTabId === t.instanceId) {
          activeSecondaryId = t.instanceId;
        }
      }
    }
  }
  if (secondaryTabs.length === 0) {
    return primary;
  }
  const resolvedActive =
    responsiveActiveTabId && secondaryTabs.some((t) => t.instanceId === responsiveActiveTabId)
      ? responsiveActiveTabId
      : activeSecondaryId || secondaryTabs[0].instanceId;

  const consolidatedSecondary: WorkbenchGroupNode = {
    kind: 'group',
    id: 'group-responsive-secondary',
    tabs: secondaryTabs,
    activeTabId: resolvedActive,
  };
  const chatOnly: WorkbenchGroupNode = {
    ...primary,
    tabs: primary.tabs.filter((t) => t.panelId === 'chat'),
    activeTabId: primary.tabs.find((t) => t.panelId === 'chat')?.instanceId ?? primary.activeTabId,
  };

  // Projection only: never write narrow-screen geometry to the saved tree.
  const minChat = minWidthForNode(chatOnly);
  const minSide = minWidthForNode(consolidatedSecondary) + 5; // splitter
  if (containerWidth < minChat + minSide) {
    return makeSplit('split-responsive-drawer', 'horizontal', 0.5, chatOnly, consolidatedSecondary);
  }
  const ratio = Math.max(minChat / containerWidth,
    Math.min(1 - minSide / containerWidth, responsiveRatio ?? (state.templateId === 'default' ? 0.73 : 0.56)));
  return makeSplit('split-responsive-h', 'horizontal', ratio, chatOnly, consolidatedSecondary);
}

// --- Mini Diagram Boxes for LayoutsDrawer ---

export type DiagramRect = { x: number; y: number; w: number; h: number; dashed?: boolean };

export function computeDiagramRects(
  node: WorkbenchNode,
  box: { x: number; y: number; w: number; h: number } = { x: 19, y: 0, w: 81, h: 64 },
  out: DiagramRect[] = [{ x: 0, y: 0, w: 17, h: 64 }],
): DiagramRect[] {
  const gap = 2;
  if (node.kind === 'group') {
    out.push({ x: box.x, y: box.y, w: Math.max(4, box.w), h: Math.max(4, box.h) });
    return out;
  }
  if (node.direction === 'horizontal') {
    const firstW = Math.max(6, (box.w - gap) * node.ratio);
    const secondW = Math.max(6, box.w - gap - firstW);
    computeDiagramRects(node.first, { x: box.x, y: box.y, w: firstW, h: box.h }, out);
    computeDiagramRects(node.second, { x: box.x + firstW + gap, y: box.y, w: secondW, h: box.h }, out);
  } else {
    const firstH = Math.max(6, (box.h - gap) * node.ratio);
    const secondH = Math.max(6, box.h - gap - firstH);
    computeDiagramRects(node.first, { x: box.x, y: box.y, w: box.w, h: firstH }, out);
    computeDiagramRects(node.second, { x: box.x, y: box.y + firstH + gap, w: box.w, h: secondH }, out);
  }
  return out;
}

// --- Validation, Persistence & Idempotent nexus.layout.v1 Migration ---

function parseNode(raw: unknown, depth = 0): WorkbenchNode | null {
  if (!raw || typeof raw !== 'object' || depth > 12) return null;
  const obj = raw as Record<string, unknown>;
  if (obj.kind === 'group' && typeof obj.id === 'string' && Array.isArray(obj.tabs)) {
    const tabs: PanelInstance[] = [];
    for (const t of obj.tabs) {
      if (!t || typeof t !== 'object') continue;
      const item = t as Record<string, unknown>;
      if (typeof item.panelId !== 'string' || !item.panelId.trim()) continue;
      const instanceId = typeof item.instanceId === 'string' && item.instanceId ? item.instanceId : `${obj.id}:${item.panelId}`;
      tabs.push(makePanel(item.panelId, instanceId));
    }
    if (!tabs.length) return null;
    const activeTabId = typeof obj.activeTabId === 'string' && tabs.some((t) => t.instanceId === obj.activeTabId)
      ? obj.activeTabId
      : tabs[0].instanceId;
    return {
      kind: 'group',
      id: obj.id,
      tabs,
      activeTabId,
      ...(obj.collapsed === true ? { collapsed: true } : {}),
    };
  }
  if (obj.kind === 'split' && typeof obj.id === 'string' && (obj.direction === 'horizontal' || obj.direction === 'vertical')) {
    const first = parseNode(obj.first, depth + 1);
    const second = parseNode(obj.second, depth + 1);
    if (!first && !second) return null;
    if (!first) return second;
    if (!second) return first;
    return makeSplit(obj.id, obj.direction, typeof obj.ratio === 'number' ? obj.ratio : 0.5, first, second);
  }
  return null;
}

type LegacyLayoutV1 = {
  mode?: string;
  template?: string;
  shape?: string;
  zones?: { main?: string; right?: string; bottom?: string; bottom2?: string };
  custom?: Array<{ id?: string; name?: string; shape?: string; zones?: { main?: string; right?: string; bottom?: string; bottom2?: string } }>;
};

function cleanZonePanel(value: unknown, seen: Set<string>): string | undefined {
  if (typeof value !== 'string') return undefined;
  const trimmed = value.trim();
  if (!trimmed || trimmed === 'chat' || seen.has(trimmed)) return undefined;
  seen.add(trimmed);
  return trimmed;
}

function legacyZonesToTree(zones: LegacyLayoutV1['zones'], shape?: string): WorkbenchNode {
  const seen = new Set<string>();
  const right = cleanZonePanel(zones?.right, seen);
  const bottom = cleanZonePanel(zones?.bottom, seen);
  const bottom2 = cleanZonePanel(zones?.bottom2, seen);

  const mainGroup = makeGroup('group-main', ['chat']);
  const isPair = shape === 'default' || shape === 'basic';

  if (isPair) {
    const rightTabs: string[] = [];
    if (shape === 'default' && right && bottom2) rightTabs.push('overview');
    if (right && !rightTabs.includes(right)) rightTabs.push(right);
    if (bottom2 && !rightTabs.includes(bottom2)) rightTabs.push(bottom2);
    let rightNode: WorkbenchNode | null = rightTabs.length ? makeGroup('group-right', rightTabs) : null;
    if (bottom) {
      const bottomGroup = makeGroup('group-bottom', [bottom]);
      rightNode = rightNode ? makeSplit('split-right', 'vertical', 0.62, rightNode, bottomGroup) : bottomGroup;
    }
    return rightNode ? makeSplit('split-root', 'horizontal', shape === 'default' ? 0.73 : 0.58, mainGroup, rightNode) : mainGroup;
  }

  let top: WorkbenchNode = right ? makeSplit('split-top', 'horizontal', 0.64, mainGroup, makeGroup('group-right', [right])) : mainGroup;
  if (bottom && bottom2) {
    top = makeSplit(
      'split-root',
      'vertical',
      0.7,
      top,
      makeSplit('split-bottom', 'horizontal', 0.56, makeGroup('group-bottom-left', [bottom]), makeGroup('group-bottom-right', [bottom2])),
    );
  } else if (bottom || bottom2) {
    top = makeSplit('split-root', 'vertical', 0.72, top, makeGroup('group-bottom', [(bottom ?? bottom2)!]));
  }
  return normalizeTree(top);
}

/** Idempotently migrates a legacy nexus.layout.v1 JSON payload into WorkbenchState v2. */
export function migrateLegacyLayoutV1(raw: string | null | undefined): WorkbenchState | null {
  if (!raw) return null;
  let parsed: unknown;
  try { parsed = JSON.parse(raw); } catch { return null; }
  if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) return null;
  const d = parsed as LegacyLayoutV1;
  const mode: WorkbenchMode = d.mode === 'advanced' ? 'advanced' : 'simple';
  const customTemplates: WorkbenchTemplate[] = Array.isArray(d.custom)
    ? d.custom
        .filter((t) => t && typeof t.id === 'string' && typeof t.name === 'string' && t.zones && typeof t.zones === 'object')
        .map((t) => ({
          id: `custom:${String(t.id).replace(/^custom:/, '')}` as WorkbenchTemplateId,
          name: String(t.name).slice(0, 40),
          builtin: false,
          root: legacyZonesToTree(t.zones, t.shape),
        }))
    : [];
  const allIds = new Set<string>([...BUILTIN_TEMPLATES.map((t) => t.id), ...customTemplates.map((t) => t.id)]);
  const rawTemplate = typeof d.template === 'string' ? d.template : '';
  const normalizedTemplate = allIds.has(rawTemplate)
    ? rawTemplate
    : allIds.has(`custom:${rawTemplate}`)
      ? `custom:${rawTemplate}`
      : 'default';
  const templateId = normalizedTemplate as WorkbenchTemplateId;
  const hasRecognizedZone =
    d.zones &&
    typeof d.zones === 'object' &&
    (['main', 'right', 'bottom', 'bottom2'] as const).some((k) => typeof d.zones?.[k] === 'string' && d.zones[k]!.trim() !== '');
  const root = hasRecognizedZone
    ? legacyZonesToTree(d.zones, d.shape ?? templateId)
    : cloneTree((BUILTIN_TEMPLATES.find((t) => t.id === templateId) ?? BUILTIN_TEMPLATES[0]).root);
  return {
    version: 2,
    mode,
    templateId,
    root: normalizeTree(root),
    customTemplates,
  };
}

export function parseWorkbenchState(raw: string | null | undefined): WorkbenchState | null {
  if (!raw) return null;
  let data: unknown;
  try { data = JSON.parse(raw); } catch { return null; }
  if (!data || typeof data !== 'object' || Array.isArray(data)) return null;
  const d = data as Partial<WorkbenchState>;
  if (d.version !== 2) return null;
  const root = parseNode(d.root);
  if (!root) return null;
  const customTemplates: WorkbenchTemplate[] = Array.isArray(d.customTemplates)
    ? d.customTemplates
        .map((t) => {
          if (!t || typeof t !== 'object') return null;
          const item = t as Partial<WorkbenchTemplate>;
          if (typeof item.id !== 'string' || typeof item.name !== 'string') return null;
          const parsedRoot = parseNode(item.root);
          if (!parsedRoot) return null;
          return {
            id: `custom:${item.id.replace(/^custom:/, '')}` as WorkbenchTemplateId,
            name: item.name.slice(0, 40),
            builtin: false,
            root: normalizeTree(parsedRoot),
          };
        })
        .filter((t): t is WorkbenchTemplate => t !== null)
    : [];
  const allIds = new Set<string>([...BUILTIN_TEMPLATES.map((t) => t.id), ...customTemplates.map((t) => t.id)]);
  const templateId: WorkbenchTemplateId =
    typeof d.templateId === 'string' && allIds.has(d.templateId) ? (d.templateId as WorkbenchTemplateId) : 'default';
  const mode: WorkbenchMode = d.mode === 'advanced' ? 'advanced' : 'simple';
  return {
    version: 2,
    mode,
    templateId,
    root: normalizeTree(root),
    customTemplates,
  };
}

/** Loads v2 state, or migrates legacy nexus.layout.v1 (without deleting v1 so rollback stays intact). */
export function loadWorkbenchState(storage: StorageLike | null | undefined): WorkbenchState {
  try {
    const v2 = parseWorkbenchState(storage?.getItem(WORKBENCH_STORAGE_KEY));
    if (v2) return v2;
    const migrated = migrateLegacyLayoutV1(storage?.getItem(LEGACY_LAYOUT_STORAGE_KEY));
    if (migrated) return migrated;
  } catch { /* fall back to default */ }
  return defaultWorkbenchState();
}

export function saveWorkbenchState(state: WorkbenchState, storage: StorageLike | null | undefined): void {
  try {
    storage?.setItem(WORKBENCH_STORAGE_KEY, JSON.stringify(state));
  } catch { /* storage unavailable; state remains active for current session */ }
}
