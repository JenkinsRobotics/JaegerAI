// Keyboard shortcuts for the chat module: new chat, focus the composer, stop a streaming reply, and the help sheet.
// Pure matching plus a tiny installer, so the rules are tested without a DOM.

import {bindings,override} from './shortcutOverrides.ts';

export type Shortcut = 'new-chat' | 'focus-composer' | 'stop' | 'toggle-help' | 'toggle-review' | 'toggle-tasks';
export type Platform = 'mac' | 'other';
export type KeyLike = { key: string; metaKey: boolean; ctrlKey: boolean; altKey: boolean; shiftKey: boolean; repeat?: boolean; isComposing?: boolean; preventDefault?: () => void };
export type ShortcutHandlers = Partial<Record<Shortcut, () => void>>;

export function platformFor(userAgent: string | undefined, platform?: string): Platform {
  const s = `${platform ?? ''} ${userAgent ?? ''}`.toLowerCase();
  return /mac|iphone|ipad|ipod/.test(s) ? 'mac' : 'other';
}

/** Which shortcut a keydown is, or null. Escape counts only without modifiers and never while an IME is composing. */
export function matchShortcut(e: KeyLike): Shortcut | null {
  return override(e,defaultShortcut(e));
}

function defaultShortcut(e: KeyLike): Shortcut | null {
  if (e.isComposing) return null;
  const key = e.key.length === 1 ? e.key.toLowerCase() : e.key;
  const mod = e.metaKey || e.ctrlKey;
  if (e.altKey) return null;
  if (key==='n'&&e.ctrlKey&&e.metaKey&&!e.shiftKey)return 'new-chat';
  if (mod && e.shiftKey) {
    if (key === 'r') return 'toggle-review';
    if (key === 't') return 'toggle-tasks';
    return null;
  }
  if (mod && !e.shiftKey) {
    if (key === 'k') return 'new-chat';
    if (key === 'l') return 'focus-composer';
    if (key === '/') return 'toggle-help';
    return null;
  }
  if (key === 'Escape' && !mod) return 'stop';
  return null;
}

export function shortcutLabel(shortcut: Shortcut, os: Platform): string {
  const custom = bindings()[shortcut];
  if (custom !== undefined) return custom || 'Unassigned';
  const mod = os === 'mac' ? '⌘' : 'Ctrl+';
  switch (shortcut) {
    case 'new-chat': return `${mod}K`;
    case 'focus-composer': return `${mod}L`;
    case 'toggle-help': return `${mod}/`;
    case 'toggle-review': return os === 'mac' ? '⌘⇧R' : 'Ctrl+Shift+R';
    case 'toggle-tasks': return os === 'mac' ? '⌘⇧T' : 'Ctrl+Shift+T';
    case 'stop': return 'Esc';
  }
}

export function shortcutList(os: Platform): { shortcut: Shortcut; keys: string; label: string }[] {
  return [
    { shortcut: 'new-chat', keys: shortcutLabel('new-chat', os), label: 'New chat' },
    { shortcut: 'focus-composer', keys: shortcutLabel('focus-composer', os), label: 'Focus the message box' },
    { shortcut: 'stop', keys: shortcutLabel('stop', os), label: 'Stop the reply in progress' },
    { shortcut: 'toggle-review', keys: shortcutLabel('toggle-review', os), label: 'Toggle diff review pane' },
    { shortcut: 'toggle-tasks', keys: shortcutLabel('toggle-tasks', os), label: 'Toggle background task roster' },
    { shortcut: 'toggle-help', keys: shortcutLabel('toggle-help', os), label: 'Show or hide this help' },
  ];
}

type Target = { addEventListener(type: 'keydown', fn: (e: KeyLike) => void): void; removeEventListener(type: 'keydown', fn: (e: KeyLike) => void): void };

/** Run the handler for whichever shortcut was pressed; a shortcut with no handler does nothing. */
export function handleShortcut(e: KeyLike, handlers: ShortcutHandlers): boolean {
  const shortcut = matchShortcut(e);
  if (!shortcut) return false;
  const handler = handlers[shortcut];
  if (!handler) return false;
  handler();
  return true;
}

/** Listen for shortcuts on a target (the module's root or the document). Returns the remover. */
export function installShortcuts(target: Target, handlers: ShortcutHandlers): () => void {
  const listener = (e: KeyLike) => {
    if (handleShortcut(e, handlers)) e.preventDefault?.();  };
  target.addEventListener('keydown', listener);
  return () => target.removeEventListener('keydown', listener);
}