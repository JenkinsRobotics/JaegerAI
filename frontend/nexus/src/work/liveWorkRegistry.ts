// Pluggable Live Work view registry. Registers 'checklist' and 'office' at module load.
// Uses React.lazy + createElement so the registry is pure TypeScript and testable under node --test.

import { createElement, lazy } from 'react';
import { Building2, ListChecks } from 'lucide-react';
import type { LiveWorkViewPlugin } from './liveWorkPlugin.ts';

export interface LiveWorkRegistry {
  registerLiveWorkView: (plugin: LiveWorkViewPlugin) => void;
  listLiveWorkViews: () => readonly LiveWorkViewPlugin[];
  getLiveWorkView: (id: string) => LiveWorkViewPlugin | undefined;
}

export function createLiveWorkRegistry(): LiveWorkRegistry {
  const plugins = new Map<string, LiveWorkViewPlugin>();

  return {
    registerLiveWorkView(plugin: LiveWorkViewPlugin): void {
      const id = plugin.id.trim();
      if (!id) {
        throw new Error('Live work view plugin id must be non-empty');
      }
      if (plugins.has(id)) {
        throw new Error(`Duplicate live work view plugin id: ${id}`);
      }
      plugins.set(id, { ...plugin, id });
    },

    listLiveWorkViews(): readonly LiveWorkViewPlugin[] {
      return Array.from(plugins.values());
    },

    getLiveWorkView(id: string): LiveWorkViewPlugin | undefined {
      return plugins.get(id);
    },
  };
}

const defaultRegistry = createLiveWorkRegistry();

const LazyChecklistView = lazy(() =>
  import('./LiveChecklistView.tsx').then((m) => ({ default: m.LiveChecklistView })),
);
const LazyOfficeView = lazy(() =>
  import('./OfficeLiveWorkView.tsx').then((m) => ({ default: m.OfficeLiveWorkView })),
);

defaultRegistry.registerLiveWorkView({
  id: 'checklist',
  label: 'Checklist',
  icon: createElement(ListChecks, { size: 14, strokeWidth: 1.8 }),
  Component: LazyChecklistView,
});

defaultRegistry.registerLiveWorkView({
  id: 'office',
  label: 'Office',
  icon: createElement(Building2, { size: 14, strokeWidth: 1.8 }),
  Component: LazyOfficeView,
});

export function registerLiveWorkView(plugin: LiveWorkViewPlugin): void {
  defaultRegistry.registerLiveWorkView(plugin);
}

export function listLiveWorkViews(): readonly LiveWorkViewPlugin[] {
  return defaultRegistry.listLiveWorkViews();
}

export function getLiveWorkView(id: string): LiveWorkViewPlugin | undefined {
  return defaultRegistry.getLiveWorkView(id);
}
