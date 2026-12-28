import { findDestination } from './destinations.ts';
// Declarative Dockable Panel Registry — Single source of truth for every panel
// that can be opened in any Workbench group, dragged between groups, or added via the '+' menu.

export type PanelId =
  | 'chat'
  | 'overview'
  | 'files'
  | 'browser'
  | 'terminal'
  | 'review'
  | 'logs'
  | 'routines'
  | 'worldview'
  | 'avatar'
  | 'office'
  | 'work'
  | 'machine';

export type PanelGroupCategory = 'primary' | 'core' | 'extended' | 'extension';

export type PanelDef = {
  id: PanelId;
  label: string;
  category: PanelGroupCategory;
  /** Whether the panel appears in the '+' "OPEN IN THIS PANEL" menu. */
  inAddMenu: boolean;
  /** Primary conversation cannot be evicted from the workspace. */
  protected?: boolean;
  /** Minimum readable width in pixels before responsive consolidation kicks in. */
  minWidthPx: number;
  /** Minimum usable height in pixels. */
  minHeightPx: number;
  /** Whether this panel represents an optional/lazy extension whose failure must not crash the shell. */
  optionalExtension?: boolean;
  /** Short description for accessibility and command palette. */
  description: string;
};

export const PANEL_REGISTRY: readonly PanelDef[] = [
  {
    id: 'chat',
    label: findDestination('chat')!.label,
    category: 'primary',
    inAddMenu: false,
    protected: true,
    minWidthPx: 340,
    minHeightPx: 260,
    description: 'Primary Jaeger conversation thread',
  },
  {
    id: 'overview',
    label: 'Overview',
    category: 'core',
    inAddMenu: true,
    minWidthPx: 300,
    minHeightPx: 220,
    description: 'Agent profile, readiness status, and active routines',
  },
  {
    id: 'files',
    label: 'Files',
    category: 'core',
    inAddMenu: true,
    minWidthPx: 280,
    minHeightPx: 200,
    description: 'Workspace file explorer, reader, and LSP diagnostics',
  },
  {
    id: 'browser',
    label: 'Browser',
    category: 'core',
    inAddMenu: true,
    minWidthPx: 320,
    minHeightPx: 220,
    description: 'Embedded web preview for links and supervised browsing',
  },
  {
    id: 'terminal',
    label: 'Terminal',
    category: 'core',
    inAddMenu: true,
    minWidthPx: 280,
    minHeightPx: 160,
    description: 'Interactive PTY shell in the active Jaeger workspace',
  },
  {
    id: 'review',
    label: 'Review',
    category: 'core',
    inAddMenu: true,
    minWidthPx: 300,
    minHeightPx: 200,
    description: 'Session diffs, changed files, and checkpoints',
  },
  {
    id: 'logs',
    label: findDestination('logs')!.label,
    category: 'extended',
    inAddMenu: true,
    minWidthPx: 280,
    minHeightPx: 160,
    description: 'Live Gateway event stream and diagnostic log',
  },
  {
    id: 'routines',
    label: (findDestination('routines')?.label ?? 'Routines'),
    category: 'extended',
    inAddMenu: true,
    minWidthPx: 280,
    minHeightPx: 200,
    description: 'Quick routine toggles and creation',
  },
  {
    id: 'work',
    label: findDestination('work')!.label,
    category: 'extended',
    inAddMenu: true,
    minWidthPx: 320,
    minHeightPx: 220,
    description: 'Orchestration queue, assignments, and work review',
  },
  {
    id: 'worldview',
    label: 'Worldview',
    category: 'extension',
    inAddMenu: true,
    minWidthPx: 360,
    minHeightPx: 260,
    optionalExtension: true,
    description: 'Optional 3D geospatial globe extension',
  },
  {
    id: 'avatar',
    label: 'Avatar',
    category: 'extension',
    inAddMenu: true,
    minWidthPx: 280,
    minHeightPx: 240,
    optionalExtension: true,
    description: 'Optional 3D VRM / living avatar stage',
  },
  {
    id: 'office',
    label: findDestination('office')!.label,
    category: 'extension',
    inAddMenu: true,
    minWidthPx: 340,
    minHeightPx: 240,
    optionalExtension: true,
    description: 'Optional multi-agent live office visualization',
  },
  {
    id: 'machine',
    label: findDestination('machine')!.label,
    category: 'extension',
    inAddMenu: true,
    minWidthPx: 320,
    minHeightPx: 220,
    optionalExtension: true,
    description: 'Apple Silicon telemetry, Droid hardware, and stack controls',
  },
];

export const PANEL_BY_ID: Record<PanelId, PanelDef> = Object.fromEntries(
  PANEL_REGISTRY.map((p) => [p.id, p]),
) as Record<PanelId, PanelDef>;

export const DOCKABLE_PANELS: readonly PanelDef[] = PANEL_REGISTRY.filter((p) => p.id !== 'chat');

export const ADD_MENU_PANELS: readonly PanelDef[] = PANEL_REGISTRY.filter((p) => p.inAddMenu);

export function isValidPanelId(value: unknown): value is PanelId {
  return typeof value === 'string' && Object.prototype.hasOwnProperty.call(PANEL_BY_ID, value);
}

export function panelLabel(id: PanelId): string {
  return PANEL_BY_ID[id]?.label ?? id;
}
