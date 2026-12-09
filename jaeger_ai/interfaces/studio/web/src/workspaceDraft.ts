/** Keep unsaved workspace edits when changing sections or reloading this window. */
export type OpenFile = {path: string; text: string; cut: boolean; revision: string | null; read_only?: boolean};
type Draft = {open: OpenFile; name: string; text: string};
const KEY = 'agent-workspace-file-draft';
export function readWorkspaceDraft(): Draft | null {
  try {
    const d = JSON.parse(sessionStorage.getItem(KEY) || 'null');
    return d && typeof d.name === 'string' && typeof d.text === 'string' && typeof d.open?.path === 'string'
      && typeof d.open.text === 'string' && (typeof d.open.revision === 'string' || d.open.revision === null) ? d : null;
  } catch { return null; }
}
export function keepWorkspaceDraft(draft: Draft | null) {
  try { if (draft) sessionStorage.setItem(KEY, JSON.stringify(draft)); else sessionStorage.removeItem(KEY); }
  catch { /* A window may disallow session storage; saving to the workspace still works. */ }
}
