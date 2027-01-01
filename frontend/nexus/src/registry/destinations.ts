// Declarative Destination Registry — Single source of truth for primary navigation,
// modular Jaeger Market add-ons, and mobile bottom bar slots.

export type DestinationTier = 'core' | 'addon' | 'footer';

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
  /** Optional concise label used in the 5-slot phone bottom bar. */
  phoneLabel?: string;
  tier: DestinationTier;
  icon: DestinationIconId;
  description?: string;
  /** Optional shortcut hint shown in Command Palette. */
  shortcut?: string;
  /** True when the destination is backed by a modular extension that can be toggled in Market. */
  modular?: boolean;
  /** Optional target page when this nav entry acts as an alias/deep-link. */
  routesTo?: string;
};

export const CORE_DESTINATIONS: readonly DestinationDef[] = [
  { id: 'home', label: 'Home', tier: 'core', icon: 'home', description: 'Live presence, Droid face, personalities, and daily brief' },
  { id: 'chat', label: 'Chats', phoneLabel: 'Chat', tier: 'core', icon: 'message', description: 'Primary conversations and workspace' },
  { id: 'agents', label: 'Agents', tier: 'core', icon: 'robot', description: 'Manage Jaeger agents, roles, and memory' },
  { id: 'work', label: 'Work', tier: 'core', icon: 'briefcase', description: 'Tasks, projects, plans and decisions' },
  { id: 'library', label: 'Library', tier: 'core', icon: 'file', description: 'Artifacts, files, pages and collections' },
  { id: 'automations', label: 'Automations', tier: 'core', icon: 'clock', description: 'Schedules, triggers and run history' },
  { id: 'extensions', label: 'Extensions', tier: 'core', icon: 'plug', description: 'Plugins, skills and connections' },
];

/**
 * Optional / More destinations (launcher stubs Studio, Developer, Robotics removed).
 * Hiding a tab never disables its underlying Gateway service.
 */
export const ADDON_DESTINATIONS: readonly DestinationDef[] = [
  { id: 'office', label: 'Live Office', tier: 'addon', icon: 'building', modular: true, description: 'Lightweight live multi-agent status panel' },
  { id: 'machine', label: 'System', tier: 'addon', icon: 'laptop', modular: true, description: 'Apple Silicon system monitor, Droid camera, and stack controls' },
  { id: 'logs', label: 'Activity', tier: 'addon', icon: 'scroll-text', modular: true, description: 'Live Gateway dispatcher stream and runtime events' },
];

export const FOOTER_DESTINATIONS: readonly DestinationDef[] = [
  { id: 'settings', label: 'Settings', tier: 'footer', icon: 'settings', shortcut: '⌘,', description: 'Agents, models, integrations, permissions, appearance, and backups' },
];

export const ALL_DESTINATIONS: readonly DestinationDef[] = [
  ...CORE_DESTINATIONS,
  ...ADDON_DESTINATIONS,
  ...FOOTER_DESTINATIONS,
];

export function findDestination(id: string): DestinationDef | undefined {
  return ALL_DESTINATIONS.find((d) => d.id === id);
}

/** Resolve aliases and backward-compatible deep links safely. */
export function resolveDestinationId(raw: string): string {
  if (raw === 'mac' || raw === 'system') return 'machine';
  if (raw === 'jaeger') return 'chat';
  if (raw === 'research' || raw === 'artifacts') return 'library';
  if (raw === 'routines') return 'automations';
  if (raw === 'inbox') return 'work';
  if (raw === 'market' || raw === 'connections') return 'extensions';
  if (raw === 'memory-wiki') return 'settings';
  if (raw === 'studio' || raw === 'creator' || raw === 'creative' || raw === 'developer' || raw === 'robotics') return 'home';
  const found = findDestination(raw);
  if (!found) return 'chat';
  return found.routesTo ?? found.id;
}

/** Locked 5-slot phone matrix: Home / Chat / Work / Library / More. */
export const PHONE_DEFAULTS = ['home', 'chat', 'work', 'library', 'more'] as const;
export const PHONE_CHOICES: readonly DestinationDef[] = [
  ...ALL_DESTINATIONS.filter((d) => !d.routesTo),
  { id: 'more', label: 'More', tier: 'footer', icon: 'more' },
];

export function phoneTabs(value: unknown) {
  if (Array.isArray(value)) value = value.map(id => id === 'market' ? 'extensions' : id);
  const ids =
    Array.isArray(value) &&
    value.length === PHONE_DEFAULTS.length &&
    new Set(value).size === value.length &&
    value.includes('more') &&
    value.every((id) => PHONE_CHOICES.some((d) => d.id === id))
      ? value
      : PHONE_DEFAULTS;
  return ids.map((id: string) => PHONE_CHOICES.find((d) => d.id === id)!);
}

export function sidebarKey(id: string) {
  return id === 'machine' ? 'mac' : id;
}

/** The cover drawer has a dedicated Settings footer and a separate menu button. */
export function phoneMenu(tabs: readonly DestinationDef[]): DestinationDef[] {
  const chosen = tabs.filter(d => d.tier !== 'footer')
  return [...chosen, ...CORE_DESTINATIONS.filter(d => !chosen.some(t => t.id === d.id))]
}
