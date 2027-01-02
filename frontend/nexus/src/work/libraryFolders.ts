import { workKey, type WorkItem } from './workNavigation.ts';
import { useCatalog } from '../studios/store.ts';
import { useState } from 'react';

type Folder = { name: string; keys: string[] };
type Library = { folders: Folder[]; searches: string[]; pins: WorkItem[] };
export const stars = 'Starred';

function read(storageKey: string): Library {
  try {
    const data = JSON.parse(localStorage.getItem(storageKey) || 'null');
    if (data) data.pins = Array.isArray(data.pins) ? data.pins.filter((item: WorkItem) =>
      typeof item?.id === 'string' && typeof item.label === 'string' &&
      ((item.kind === 'studio' && typeof item.project === 'string') || item.kind === 'project' || item.kind === 'page' || (item.kind === 'asset' && typeof item.sessionId === 'string'))) : [];
    if (Array.isArray(data?.folders) && data.folders.every((f: Folder) =>
      typeof f?.name === 'string' && Array.isArray(f.keys) && f.keys.every(key => typeof key === 'string'))
      && Array.isArray(data.searches) && data.searches.every((q: unknown) => typeof q === 'string')) return data;
  } catch { /* Storage may be disabled. */ }
  return { folders: [{ name: stars, keys: [] }], searches: [], pins: [] };
}

// Bookmarks and searches stay on this device. Opening a record still requires Gateway access.
export function useLibraryFolders(account: string) {
  const storageKey = 'nexus.library.v1.' + encodeURIComponent(account);
  const [snapshot, set] = useState(() => ({ storageKey, data: read(storageKey) }));
  const [temporary, warn] = useState(false);
  if (snapshot.storageKey !== storageKey) set({ storageKey, data: read(storageKey) });
  const { data } = snapshot;
  function save(next: Library) {
    set({ storageKey, data: next });
    try { localStorage.setItem(storageKey, JSON.stringify(next)); warn(false); }
    catch { warn(true); }
  }
  function pin(item: WorkItem) {
    const other = data.pins.filter(p => workKey(p) !== workKey(item));
    save({ ...data, pins: other.length === data.pins.length ? [...other, item] : other });
  }
  function add(name: string) {
    if (!name || data.folders.some(f => f.name === name)) return;
    save({ ...data, folders: [...data.folders, { name, keys: [] }] });
  }
  function toggle(name: string, key: string) {
    save({ ...data, folders: data.folders.map(f => f.name !== name ? f : {
      name, keys: f.keys.includes(key) ? f.keys.filter(k => k !== key) : [...f.keys, key],
    }) });
  }
  function search(query: string) {
    if (!query.trim()) return;
    save({ ...data, searches: data.searches.includes(query)
      ? data.searches.filter(q => q !== query) : [...data.searches, query] });
  }
  const catalog = useCatalog();
  const pins = data.pins.filter(item => item.kind !== 'studio' || catalog.some(s => s.id === item.id));
  return { ...data, pins, temporary, pin, add, toggle, search };
}
export type LibraryFolders = ReturnType<typeof useLibraryFolders>;
