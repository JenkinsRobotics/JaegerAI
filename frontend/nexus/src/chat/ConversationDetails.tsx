import { useState } from 'react';
import { Brain, GitBranch, Wrench } from 'lucide-react';
import { RailGroup } from '../shell/RailGroup.tsx';
import type { ChatController } from './controller.ts';
import type { ChatState } from './state.ts';
import { lineageRows, type LineageRow } from './search-helpers.ts';

export function ConversationDetails({ state, controller, context, dismiss }: {
  state: ChatState; controller: ChatController; context: () => void; dismiss: () => void;
}) {
  const [panel, set] = useState<'tools' | 'branches'>();
  const [branches, show] = useState<LineageRow[]>();
  const id = state.sessionId;
  const calls = panel === 'tools' ? [
    ...state.rows.flatMap(row => 'tools' in row ? row.tools ?? [] : []),
    ...(state.pending?.tools ?? []),
  ].reverse() : [];
  function load() {
    if (!id || panel === 'branches') return set(undefined);
    set('branches');
    show(undefined);
    void controller.sessionLineage(id).then(data => show(data ? lineageRows(data) : [])).catch(() => show([]));
  }
  return <div className="jg-work-sections">
    <RailGroup title="This conversation" entries={[
      { id: 'context', label: 'Model & context', icon: Brain, disabled: !id, select: context },
      { id: 'tools', label: 'Tool activity', icon: Wrench, current: panel === 'tools',
        select: () => set(panel === 'tools' ? undefined : 'tools') },
      { id: 'branches', label: 'Branches', icon: GitBranch, current: panel === 'branches', disabled: !id, select: load },
    ]} />
    {panel === 'tools' && <section aria-label="Tool activity">
      {calls.length ? calls.map((call, i) => <p key={i}>{call.tool} · {call.status}</p>) : <p>No tool calls yet.</p>}
    </section>}
    {panel === 'branches' && <section aria-label="Branches">
      {!branches ? <p role="status">Loading…</p> : branches.length <= 1
        ? <p>{branches.length ? 'No other branches yet.' : 'Branches unavailable.'}</p>
        : branches.map(row => <button key={row.sessionId} disabled={row.relation === 'current' || !!row.missing || !!state.pending}
            onClick={() => { dismiss(); void controller.selectSession(row.sessionId); }}>{row.title}</button>)}
    </section>}
  </div>;
}
