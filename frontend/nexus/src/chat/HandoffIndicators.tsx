// Replaceable Grok Bot-style inline handoff markers & live working pill for Nexus chat.
import { useState } from 'react';
import { Bot, ChevronDown, Square, Users } from 'lucide-react';
import type { SubagentRun } from '../gateway/types.ts';
import {
  formatSingleHandoffLabel,
  summarizeWorkingPill,
  type HandoffEntry,
} from './handoffs.ts';
import { WorkerTrace } from './WorkerTrace.tsx';
import './handoffs.css';

function formatShortTime(ms?: number): string {
  if (!ms) return '';
  try {
    const norm = ms < 1e12 ? ms * 1000 : ms;
    return new Date(norm).toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' });
  } catch {
    return '';
  }
}

export function SingleHandoffPill({
  entry,
  onOpenAgents,
}: {
  entry: HandoffEntry;
  onOpenAgents?: () => void;
}) {
  const label = formatSingleHandoffLabel(entry);
  return (
    <div className="nx-handoff-row" data-message-id={entry.id} data-testid="handoff-single-pill">
      <details className="nx-handoff-card">
        <summary className="nx-handoff-summary">
          <span className="nx-handoff-icon" aria-hidden="true"><Bot size={13} /></span>
          <span className="nx-handoff-label">{label}</span>
          {entry.preview ? <span className="nx-handoff-preview">{entry.preview}</span> : null}
          <ChevronDown size={14} className="nx-handoff-chevron" aria-hidden="true" />
        </summary>
        <div className="nx-handoff-body">
          <div className="nx-handoff-entry">
            <div className="nx-handoff-entry-head">
              <span className="nx-handoff-entry-route">{entry.sender} → {entry.recipient}</span>
              {entry.createdAt ? <span>{formatShortTime(entry.createdAt)}</span> : null}
              <span className="nx-handoff-entry-status">{entry.status}</span>
            </div>
            <p className="nx-handoff-entry-text">{entry.content}</p>
          </div>
          {onOpenAgents ? (
            <div className="nx-handoff-footer">
              <button type="button" className="nx-handoff-action" onClick={onOpenAgents}>
                View in Agents
              </button>
            </div>
          ) : null}
        </div>
      </details>
    </div>
  );
}

export function GroupedHandoffPill({
  id,
  label,
  entries,
  onOpenAgents,
}: {
  id: string;
  label: string;
  entries: readonly HandoffEntry[];
  onOpenAgents?: () => void;
}) {
  const latest = entries[entries.length - 1];
  return (
    <div className="nx-handoff-row" data-message-id={id} data-testid="handoff-group-pill">
      <details className="nx-handoff-card">
        <summary className="nx-handoff-summary">
          <span className="nx-handoff-icon" aria-hidden="true"><Users size={13} /></span>
          <span className="nx-handoff-label">{label}</span>
          {latest?.preview ? <span className="nx-handoff-preview">{latest.preview}</span> : null}
          <ChevronDown size={14} className="nx-handoff-chevron" aria-hidden="true" />
        </summary>
        <div className="nx-handoff-body">
          {entries.map((entry) => (
            <div key={entry.id} className="nx-handoff-entry">
              <div className="nx-handoff-entry-head">
                <span className="nx-handoff-entry-route">{entry.sender} → {entry.recipient}</span>
                {entry.createdAt ? <span>{formatShortTime(entry.createdAt)}</span> : null}
                <span className="nx-handoff-entry-status">{entry.status}</span>
              </div>
              <p className="nx-handoff-entry-text">{entry.content}</p>
            </div>
          ))}
          {onOpenAgents ? (
            <div className="nx-handoff-footer">
              <button type="button" className="nx-handoff-action" onClick={onOpenAgents}>
                View in Agents
              </button>
            </div>
          ) : null}
        </div>
      </details>
    </div>
  );
}

export function LiveWorkingPill({
  subagents,
  onStop,
  onInspect,
}: {
  subagents: readonly SubagentRun[];
  onStop?: (agentId: string) => void;
  onInspect?: () => void;
}) {
  const [expanded, setExpanded] = useState(false);
  const summary = summarizeWorkingPill(subagents);
  if (!summary) return null;
  const single = summary.items.length === 1 ? summary.items[0] : null;

  return (
    <div className="nx-working-wrap" data-testid="live-working-pill" role="status" aria-live="polite">
      <div className="nx-working-pill">
        <div className="nx-working-head">
          <button
            type="button"
            className="nx-working-toggle"
            aria-expanded={expanded}
            onClick={() => setExpanded((e) => !e)}
          >
            <span className="nx-working-dot" aria-hidden="true" />
            <span className="nx-working-headline">{summary.headline}</span>
            <span className="nx-working-detail">{summary.detail}</span>
          </button>
          {single && single.canStop && onStop ? (
            <button
              type="button"
              className="nx-working-btn nx-working-btn-stop"
              aria-label={'Stop ' + single.name}
              onClick={() => onStop(single.agentId)}
            >
              <Square size={10} aria-hidden="true" /> Stop
            </button>
          ) : null}
          {onInspect ? (
            <button type="button" className="nx-working-btn" onClick={onInspect}>
              Inspect
            </button>
          ) : null}
        </div>
        {expanded ? (
          <div className="nx-working-list">
            {summary.items.map((item, index) => (
              <div key={item.agentId} className="nx-working-item">
                <span className="nx-working-item-name">{item.name}</span>
                <span className="nx-working-item-step">{item.stepLabel}</span>
                {item.elapsed ? <span className="nx-working-item-time">{item.elapsed}</span> : null}
                {item.canStop && onStop ? (
                  <button
                    type="button"
                    className="nx-working-btn nx-working-btn-stop"
                    aria-label={'Stop ' + item.name}
                    onClick={() => onStop(item.agentId)}
                  >
                    <Square size={10} aria-hidden="true" /> Stop
                  </button>
                ) : null}
                <WorkerTrace run={subagents[index]} />
              </div>
            ))}
          </div>
        ) : null}
      </div>
    </div>
  );
}
