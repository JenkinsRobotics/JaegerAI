// Discoverable keyboard shortcuts for Nexus navigation & help overlay.
// Suppresses bare shortcuts inside text inputs/contenteditable and avoids conflicts with COMMAND_REGISTRY.

import { COMMAND_REGISTRY } from '../registry/commands.ts';

export type NavigationShortcutId =
  | 'help.toggleShortcuts'
  | 'help.closeShortcuts'
  | 'nav.chat'
  | 'nav.work'
  | 'nav.liveWork'
  | 'nav.agents'
  | 'nav.settings';

export interface ShortcutEntry {
  id: string;
  group: 'Navigation' | 'Workspace' | 'Review';
  label: string;
  keys: string;
}

export const SHORTCUT_HELP_ENTRIES: readonly ShortcutEntry[] = [
  { id: 'help.toggleShortcuts', group: 'Workspace', label: 'Toggle keyboard shortcuts help', keys: '?' },
  ...COMMAND_REGISTRY.map((c) => ({
    id: c.id,
    group: 'Workspace' as const,
    label: c.label,
    keys: c.shortcutLabel,
  })),
  { id: 'nav.chat', group: 'Navigation', label: 'Go to Chat', keys: '⌥1' },
  { id: 'nav.work', group: 'Navigation', label: 'Go to Work', keys: '⌥2' },
  { id: 'nav.liveWork', group: 'Navigation', label: 'Go to Live Work', keys: '⌥3' },
  { id: 'nav.agents', group: 'Navigation', label: 'Go to Agents', keys: '⌥4' },
  { id: 'nav.settings', group: 'Navigation', label: 'Go to Settings', keys: '⌥5' },
  { id: 'review.commentLine', group: 'Review', label: 'Comment on focused diff line', keys: 'Enter / Space' },
  { id: 'review.submitComment', group: 'Review', label: 'Save inline review comment', keys: '⌘Enter' },
];

export interface ShortcutKeyEventLike {
  key: string;
  code?: string;
  metaKey?: boolean;
  ctrlKey?: boolean;
  altKey?: boolean;
  shiftKey?: boolean;
  defaultPrevented?: boolean;
  target?: unknown;
}

export function isEditableTarget(target: unknown): boolean {
  if (!target || typeof target !== 'object') return false;
  const el = target as {
    tagName?: string;
    isContentEditable?: boolean;
    getAttribute?: (name: string) => string | null;
    closest?: (sel: string) => unknown;
  };
  const tag = typeof el.tagName === 'string' ? el.tagName.toUpperCase() : '';
  if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT') return true;
  if (el.isContentEditable === true) return true;
  const role = typeof el.getAttribute === 'function' ? (el.getAttribute('role') || '').toLowerCase() : '';
  if (role === 'textbox' || role === 'combobox' || role === 'searchbox') return true;
  if (typeof el.closest === 'function') {
    if (el.closest('input, textarea, select, [contenteditable="true"], [contenteditable=""]')) return true;
  }
  return false;
}

export function matchNavigationShortcut(
  e: ShortcutKeyEventLike,
  options?: { helpOpen?: boolean },
): NavigationShortcutId | null {
  if (e.defaultPrevented) return null;

  if (options?.helpOpen && e.key === 'Escape') {
    return 'help.closeShortcuts';
  }

  // Never fire bare or Alt navigation shortcuts when typing in an editable element.
  if (isEditableTarget(e.target)) return null;

  const hasMod = Boolean(e.metaKey || e.ctrlKey);
  if (hasMod) return null;

  if (!e.altKey && (e.key === '?' || (e.shiftKey && e.code === 'Slash'))) {
    return 'help.toggleShortcuts';
  }

  if (e.altKey && !e.shiftKey) {
    const digit = e.code?.startsWith('Digit') ? e.code.slice(5) : e.key;
    if (digit === '1') return 'nav.chat';
    if (digit === '2') return 'nav.work';
    if (digit === '3') return 'nav.liveWork';
    if (digit === '4') return 'nav.agents';
    if (digit === '5') return 'nav.settings';
  }

  return null;
}
