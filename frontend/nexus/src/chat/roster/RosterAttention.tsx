// Active & attention view for Workstream D (takes over attention items and assignments from overview/Home.tsx).
import { useMemo, useState } from 'react';
import { AlertCircle, CheckCircle2, Eye, MessageSquare, PlayCircle, X } from 'lucide-react';
import {
  buildRosterAttention,
  filterAttentionItems,
  type AttentionBucket,
  type AttentionEntry,
  type AttentionFilter,
  type DecisionCardInput,
  type PendingApprovalInput,
  type RosterAttentionInput,
  type RosterAttentionModel,
} from './roster-attention-model.ts';

export {
  buildRosterAttention,
  filterAttentionItems,
  type AttentionBucket,
  type AttentionEntry,
  type AttentionFilter,
  type DecisionCardInput,
  type PendingApprovalInput,
  type RosterAttentionInput,
  type RosterAttentionModel,
};

export interface RosterAttentionProps {
  model: RosterAttentionModel;
  onSelectSession: (sessionId: string) => void;
  onSeeWork: (entry: AttentionEntry) => void;
  onSelectProject: (projectId: string | null) => void;
  onClose?: () => void;
}

const FILTER_LABELS: Array<{ id: AttentionFilter; label: string }> = [
  { id: 'all', label: 'All' },
  { id: 'needs_you', label: 'Needs you' },
  { id: 'working', label: 'Working' },
  { id: 'stalled', label: 'Failed' },
  { id: 'done', label: 'Done' },
];

export function RosterAttention({
  model,
  onSelectSession,
  onSeeWork,
  onSelectProject,
  onClose,
}: RosterAttentionProps) {
  const [filter, setFilter] = useState<AttentionFilter>('all');
  const visible = useMemo(() => filterAttentionItems(model, filter), [model, filter]);

  return (
    <section className="jg-roster-attention" aria-label="Active and attention">
      <header className="jg-roster-attention-head">
        <h2>Active and attention</h2>
        {onClose ? (
          <button type="button" className="jg-roster-icon-btn" aria-label="Close Active and attention" onClick={onClose}>
            <X size={14} aria-hidden="true" />
          </button>
        ) : null}
      </header>

      <div className="jg-roster-chips" role="group" aria-label="Filter active items by status">
        {FILTER_LABELS.map((f) => (
          <button
            key={f.id}
            type="button"
            className={'jg-roster-chip' + (filter === f.id ? ' jg-roster-chip--active' : '')}
            aria-pressed={filter === f.id}
            onClick={() => setFilter(f.id)}
          >
            <span>{f.label}</span>
            <span className="jg-roster-chip-count">{model.counts[f.id]}</span>
          </button>
        ))}
      </div>

      {model.projects.length > 0 ? (
        <div className="jg-roster-chips" role="group" aria-label="Filter active items by project">
          <button
            type="button"
            className={'jg-roster-chip' + (!model.selectedProjectId ? ' jg-roster-chip--active' : '')}
            aria-pressed={!model.selectedProjectId}
            onClick={() => onSelectProject(null)}
          >
            All projects
          </button>
          {model.projects.map((p) => (
            <button
              key={p}
              type="button"
              className={'jg-roster-chip' + (model.selectedProjectId === p ? ' jg-roster-chip--active' : '')}
              aria-pressed={model.selectedProjectId === p}
              onClick={() => onSelectProject(model.selectedProjectId === p ? null : p)}
            >
              {p}
            </button>
          ))}
        </div>
      ) : null}

      {visible.length === 0 ? (
        <p className="jg-roster-empty" role="status">Nothing needs attention right now.</p>
      ) : (
        <ul className="jg-roster-attention-list" role="list">
          {visible.map((item) => (
            <li key={item.id} className="jg-roster-attention-item" data-bucket={item.bucket}>
              <div className="jg-roster-attention-meta">
                <span className="jg-roster-attention-icon" aria-hidden="true">
                  {item.bucket === 'working' ? <PlayCircle size={13} /> : item.bucket === 'done' ? <CheckCircle2 size={13} /> : <AlertCircle size={13} />}
                </span>
                <div className="jg-roster-attention-text">
                  <span className="jg-roster-attention-title">{item.title}</span>
                  <span className="jg-roster-attention-sub">
                    {item.statusLabel}
                    {item.projectId ? (' · ' + item.projectId) : ''}
                    {item.failureReason ? (' · ' + item.failureReason) : ''}
                  </span>
                </div>
              </div>
              <div className="jg-roster-attention-actions">
                {item.sessionId ? (
                  <button
                    type="button"
                    className="jg-roster-icon-btn"
                    aria-label={'Open chat for ' + item.title}
                    onClick={() => onSelectSession(item.sessionId!)}
                  >
                    <MessageSquare size={13} aria-hidden="true" />
                  </button>
                ) : null}
                {(item.assignmentId || item.runId) ? (
                  <button
                    type="button"
                    className="jg-roster-icon-btn"
                    aria-label={'See work for ' + item.title}
                    onClick={() => onSeeWork(item)}
                  >
                    <Eye size={13} aria-hidden="true" />
                  </button>
                ) : null}
              </div>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
