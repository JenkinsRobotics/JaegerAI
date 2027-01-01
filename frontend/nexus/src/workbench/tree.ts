// Genuine Recursive Split-Tree Workbench Model
// Every layout (Default, Basic, Focus, Terminal deck, Quad, custom grids, and live drags)
// is represented as a single recursive WorkbenchNode tree with zero hardcoded slot hacks.
// The public model re-exports these types and builders for compatibility.

import { isValidPanelId, type PanelId } from '../registry/panels.ts';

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
  /** Last selected tab when several saved groups share one narrow tab strip. */
  focusedTabId?: string;
};

export type StorageLike = {
  getItem(key: string): string | null;
  setItem(key: string, value: string): void;
};

export const WORKBENCH_STORAGE_KEY = 'jaeger.workbench.v2';
export const LEGACY_LAYOUT_STORAGE_KEY = 'nexus.layout.v1';

const MIN_RATIO = 0.15;
const MAX_RATIO = 0.85;

export function clampRatio(r: number): number {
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
