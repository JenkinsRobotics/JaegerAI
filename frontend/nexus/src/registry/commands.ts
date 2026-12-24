// Central Command & Shortcut Registry for Shell + Workbench + Command Palette.

export type CommandId =
  | 'workbench.toggleLayouts'
  | 'workbench.toggleRightPanel'
  | 'workbench.toggleTerminal'
  | 'shell.toggleSidebar'
  | 'shell.openSearch'
  | 'shell.openSettings'
  | 'chat.newSession';

export type CommandDef = {
  id: CommandId;
  label: string;
  shortcutLabel: string;
  matchEvent: (e: KeyboardEvent) => boolean;
};

const isMod = (e: KeyboardEvent) => e.metaKey || e.ctrlKey;

export const COMMAND_REGISTRY: readonly CommandDef[] = [
  {
    id: 'workbench.toggleLayouts',
    label: 'Open Layouts',
    shortcutLabel: '⌘⇧\\',
    matchEvent: (e) => isMod(e) && e.shiftKey && (e.code === 'Backslash' || e.key === '\\' || e.key === '|'),
  },
  {
    id: 'workbench.toggleRightPanel',
    label: 'Toggle Right Panel',
    shortcutLabel: '⌘\\',
    matchEvent: (e) => isMod(e) && !e.shiftKey && !e.altKey && (e.code === 'Backslash' || e.key === '\\'),
  },
  {
    id: 'workbench.toggleTerminal',
    label: 'Toggle Terminal Panel',
    shortcutLabel: '⌘J',
    matchEvent: (e) => isMod(e) && !e.shiftKey && !e.altKey && e.key.toLowerCase() === 'j',
  },
  {
    id: 'shell.toggleSidebar',
    label: 'Toggle Navigation Sidebar',
    shortcutLabel: '⌘B',
    matchEvent: (e) => isMod(e) && !e.shiftKey && !e.altKey && e.key.toLowerCase() === 'b',
  },
  {
    id: 'shell.openSearch',
    label: 'Search & Command Palette',
    shortcutLabel: '⌘K',
    matchEvent: (e) => isMod(e) && !e.shiftKey && !e.altKey && e.key.toLowerCase() === 'k',
  },
  {
    id: 'shell.openSettings',
    label: 'Open Settings',
    shortcutLabel: '⌘,',
    matchEvent: (e) => isMod(e) && !e.shiftKey && !e.altKey && e.key === ',',
  },
];

export function matchCommand(e: KeyboardEvent): CommandId | null {
  for (const cmd of COMMAND_REGISTRY) {
    if (cmd.matchEvent(e)) return cmd.id;
  }
  return null;
}
