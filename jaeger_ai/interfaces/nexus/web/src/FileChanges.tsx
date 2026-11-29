import { FileDiff } from 'lucide-react';
import { useId, useState } from 'react';
import type { FileChange, Tool } from './chat.ts';
import './file-changes.css';

function Counts({ added, removed }: Pick<FileChange, 'added' | 'removed'>) {
  return <span className="file-change-counts" aria-label={`${added} additions, ${removed} deletions`}>
    <span className="file-change-added">+{added}</span>
    <span className="file-change-removed">−{removed}</span>
  </span>;
}

export function FileChanges({ tools }: { tools: Tool[] }) {
  const [open, setOpen] = useState(false);
  const entriesId = useId();
  const files = new Map<string, FileChange[]>();
  let added = 0;
  let removed = 0;
  let editCount = 0;
  for (const { phase, fileChange } of tools) {
    if (phase !== 'completed' || !fileChange) continue;
    const edits = files.get(fileChange.path) ?? [];
    edits.push(fileChange);
    files.set(fileChange.path, edits);
    added += fileChange.added;
    removed += fileChange.removed;
    editCount++;
  }
  if (!files.size) return null;

  return <section className="file-change-card" aria-label="File changes">
    <header>
      <FileDiff size={18} aria-hidden="true" />
      <div>
        <strong>Changed {files.size} {files.size === 1 ? 'file' : 'files'}</strong>
        {editCount > files.size && <small>Across {editCount} edits</small>}
      </div>
      <Counts added={added} removed={removed} />
      <button type="button" aria-expanded={open} aria-controls={entriesId} onClick={() => setOpen(!open)}>
        {open ? 'Hide changes' : 'View changes'}
      </button>
    </header>
    <div id={entriesId}>
      {[...files].map(([path, edits]) => <div className="file-change-entry" key={path}>
        <div className="file-change-row">
          <span className="file-change-path">{path}</span>
          <Counts added={edits.reduce((sum, edit) => sum + edit.added, 0)}
            removed={edits.reduce((sum, edit) => sum + edit.removed, 0)} />
        </div>
        {open && edits.map((edit, index) => <div className="file-change-diff" key={index}>
          {edits.length > 1 && <small>Edit {index + 1}</small>}
          {edit.diff ? <pre>{edit.diff}</pre> : <p>Diff preview unavailable for this edit.</p>}
          {edit.truncated && <small>Diff preview truncated.</small>}
        </div>)}
      </div>)}
    </div>
  </section>;
}
