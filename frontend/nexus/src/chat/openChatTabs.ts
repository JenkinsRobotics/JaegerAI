// One strip per browser window. Persist identifiers, never titles or transcripts.
const key = 'nexus.chat.open.v1';
type StoragePort = Pick<Storage, 'getItem' | 'setItem'>;
function windowStorage() {
  try { return window.sessionStorage; } catch { return null; }
}
export function createChatTabs(storage: StoragePort | null = windowStorage()) {
  let ids: string[] = [];
  try {
    const raw: unknown = JSON.parse(storage?.getItem(key) ?? '[]');
    if (Array.isArray(raw)) ids = [...new Set(raw.filter(id => typeof id === 'string' && id.trim()))];
  } catch { /* Invalid or inaccessible storage: start in memory. */ }
  const listeners = new Set<() => void>();
  function commit(next: string[]) {
    ids = next;
    try { storage?.setItem(key, JSON.stringify(ids)); } catch { /* Keep in memory. */ }
    listeners.forEach(notify => notify());
  }
  return {
    snapshot: () => ids,
    subscribe(notify: () => void) {
      listeners.add(notify);
      return () => { listeners.delete(notify); };
    },
    open(id: string) { if (id && !ids.includes(id)) commit([...ids, id]); },
    close(id: string) { if (ids.includes(id)) commit(ids.filter(k => k !== id)); },
  };
}
export const openChatTabs = createChatTabs();
