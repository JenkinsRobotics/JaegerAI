// Declarative Destination Registry — Single source of truth for primary navigation,
// secondary shortcuts, modular Jaeger Market add-ons, and mobile bottom bar slots.
// Adding a new destination only requires adding one entry here.

export type DestinationTier = 'core' | 'secondary' | 'addon' | 'footer';

export type DestinationIconId =
  | 'home' | 'developer' | 'creative' | 'robotics' | 'more'
  | 'message'
  | 'robot'
  | 'circle-square'
  | 'plug'
  | 'file'
  | 'clock'
  | 'inbox'
  | 'book-open'
  | 'building'
  | 'briefcase'
  | 'laptop'
  | 'scroll-text'
  | 'settings';

export type DestinationDef = {
  id: string;
  label: string;
  tier: DestinationTier;
  icon: DestinationIconId;
  description?: string;
  /** Optional shortcut hint shown in Command Palette. */
  shortcut?: string;
  /** True when the destination is backed by a modular extension that can be toggled in Market. */
  modular?: boolean;
  /** Optional target page when this nav entry acts as an alias/deep-link (e.g. Memory Wiki -> library). */
  routesTo?: string;
};

/**
 * Canonical desktop order. IDs remain stable for existing links.
 */
export const CORE_DESTINATIONS: readonly DestinationDef[] = [
  { id: 'home', label: 'Home', tier: 'core', icon: 'home', description: 'Objectives, attention and system health' },
  { id: 'chat', label: 'Chats', tier: 'core', icon: 'message', description: 'Primary conversations and workspace' },
  { id: 'work', label: 'Work', tier: 'core', icon: 'briefcase', description: 'TaskBoard, autonomous queues, and work reviews' },
  { id: 'agents', label: 'Agents', tier: 'core', icon: 'robot', description: 'Manage Jaeger agents, roles, and characters' },
  { id: 'library', label: 'Library', tier: 'core', icon: 'file', description: 'Knowledge, skills, files, and memory records' },
  { id: 'routines', label: 'Automations', tier: 'core', icon: 'clock', description: 'Scheduled automations and recurring checks' },
  { id: 'inbox', label: 'Inbox', tier: 'core', icon: 'inbox', description: 'Approvals, tasks, and incoming messages' },
  { id: 'connections', label: 'Connections', tier: 'core', icon: 'circle-square', description: 'Providers, MCP servers, and external channels' },
  { id: 'market', label: 'Market', tier: 'core', icon: 'plug', description: 'Enable or pin modular capabilities and extensions' },
];

/**
 * Secondary navigation below the hairline divider (matching Hermes left rail).
 */
export const SECONDARY_DESTINATIONS: readonly DestinationDef[] = [
  { id: 'jaeger', label: 'Jaeger', tier: 'secondary', icon: 'robot', description: 'Focus primary Jaeger agent and Overview', routesTo: 'chat' },
  { id: 'memory-wiki', label: 'Memory Wiki', tier: 'secondary', icon: 'book-open', description: 'Browse structured memory and knowledge wiki', routesTo: 'library' },
];

/**
 * Modular Jaeger capabilities toggleable in Jaeger Market & dockable in the Workbench.
 * Hiding a tab never disables its underlying Gateway service.
 */
export const ADDON_DESTINATIONS: readonly DestinationDef[] = [
  { id: 'robotics', label: 'Robotics', tier: 'addon', icon: 'robotics', modular: true },
  { id: 'creative', label: 'Studio', tier: 'addon', icon: 'creative', modular: true },
  { id: 'developer', label: 'Developer', tier: 'addon', icon: 'developer', modular: true },
  { id: 'office', label: 'Live Office', tier: 'addon', icon: 'building', modular: true, description: 'Visual multi-agent workspace and live activity' },
  { id: 'machine', label: 'System', tier: 'addon', icon: 'laptop', modular: true, description: 'Apple Silicon system monitor, Droid camera, and stack controls' },
  { id: 'logs', label: 'Logs', tier: 'addon', icon: 'scroll-text', modular: true, description: 'Live Gateway and runtime event stream logs' },
];

export const FOOTER_DESTINATIONS: readonly DestinationDef[] = [
  { id: 'settings', label: 'Settings', tier: 'footer', icon: 'settings', shortcut: '⌘,', description: 'Models, permissions, appearance, and backups' },
];

export const ALL_DESTINATIONS: readonly DestinationDef[] = [
  ...CORE_DESTINATIONS,
  ...SECONDARY_DESTINATIONS,
  ...ADDON_DESTINATIONS,
  ...FOOTER_DESTINATIONS,
];

export function findDestination(id: string): DestinationDef | undefined {
  return ALL_DESTINATIONS.find((d) => d.id === id);
}

/** Resolve aliases (like legacy 'mac' -> 'machine' or secondary shortcuts) safely. */
export function resolveDestinationId(raw: string): string {
  if (raw === 'mac') return 'machine';
  if (raw === 'studio' || raw === 'creator') return 'creative';
  if (raw === 'system') return 'machine';
  if (raw === 'automations') return 'routines';
  if (raw === 'research') return 'library';
  const found = findDestination(raw);
  if (!found) return 'chat';
  return found.routesTo ?? found.id;
}

export const PHONE_DEFAULTS = ['chat','work','home','inbox','more'] as const;
export const PHONE_CHOICES: readonly DestinationDef[] = [
  ...ALL_DESTINATIONS.filter(d => !d.routesTo),
  {id:'more', label:'More', tier:'footer', icon:'more'},
];
export function phoneTabs(value:unknown) {
  const ids = Array.isArray(value) && value.length === PHONE_DEFAULTS.length &&
    new Set(value).size === value.length && value.includes('more') &&
    value.every(id => PHONE_CHOICES.some(d => d.id === id)) ? value : PHONE_DEFAULTS;
  return ids.map((id:string) => PHONE_CHOICES.find(d => d.id === id)!);
}
export function sidebarKey(id:string) {
  return id === 'machine' ? 'mac' : id === 'creative' ? 'creator' : id;
}
