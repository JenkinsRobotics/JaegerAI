// Focused Lego component: Antigravity-style expandable past-session groups for a specialist agent.
// Groups sessions cleanly into Running, Needs approval, Recent, and Idle, plus an optional legacy link.
import type { ReactNode } from 'react';
import { ChevronRight, History } from 'lucide-react';
import type { AntigravitySessionGroups } from './rail-helpers.ts';

export type AgentSessionRowState = 'running' | 'needs_input' | 'idle';

export type AgentSessionGroupsProps<T extends { sessionId: string; title: string }> = {
  agentLabel: string;
  groups: AntigravitySessionGroups<T>;
  idleExpanded: boolean;
  onToggleIdle: () => void;
  renderRow: (session: T, state: AgentSessionRowState) => ReactNode;
  legacyHome?: { sessionId: string; title?: string } | null;
  selectedId?: string | null;
  onSelectLegacy?: (sessionId: string) => void;
};

export function AgentSessionGroups<T extends { sessionId: string; title: string }>({
  agentLabel,
  groups,
  idleExpanded,
  onToggleIdle,
  renderRow,
  legacyHome,
  selectedId,
  onSelectLegacy,
}: AgentSessionGroupsProps<T>) {
  const { running, needsApproval, recent, idle } = groups;
  const hasMultipleActiveBuckets =
    Number(running.length > 0) + Number(needsApproval.length > 0) + Number(recent.length > 0) > 1;

  return (
    <div className="nx-rail-agent-groups" data-agent-groups={agentLabel}>
      {needsApproval.length > 0 ? (
        <div className="nx-rail-ag-bucket" data-bucket="needs_approval">
          <div className="nx-rail-group-caption" data-state="needs_input">
            <span>Needs attention · {needsApproval.length}</span>
          </div>
          {needsApproval.map((s) => renderRow(s, 'needs_input'))}
        </div>
      ) : null}

      {running.length > 0 ? (
        <div className="nx-rail-ag-bucket" data-bucket="running">
          <div className="nx-rail-group-caption" data-state="running">
            <span>Running · {running.length}</span>
          </div>
          {running.map((s) => renderRow(s, 'running'))}
        </div>
      ) : null}

      {recent.length > 0 ? (
        <div className="nx-rail-ag-bucket" data-bucket="recent">
          {hasMultipleActiveBuckets || idle.length > 0 ? (
            <div className="nx-rail-group-caption" data-state="recent">
              <span>Recent · {recent.length}</span>
            </div>
          ) : null}
          {recent.map((s) => renderRow(s, 'idle'))}
        </div>
      ) : null}

      {idle.length > 0 ? (
        <div className="nx-rail-ag-bucket" data-bucket="idle">
          <button
            type="button"
            className="nx-rail-older-toggle"
            aria-expanded={idleExpanded}
            onClick={onToggleIdle}
          >
            <ChevronRight size={12} className="nx-rail-chevron" data-folded={!idleExpanded ? '' : undefined} />
            <span>Older ({idle.length})</span>
          </button>
          {idleExpanded ? idle.map((s) => renderRow(s, 'idle')) : null}
        </div>
      ) : null}

      {legacyHome && onSelectLegacy ? (
        <button
          type="button"
          className="nx-rail-older-toggle nx-rail-legacy-link"
          aria-current={selectedId === legacyHome.sessionId ? 'true' : undefined}
          title={`Open legacy phone thread (${legacyHome.sessionId})`}
          onClick={() => onSelectLegacy(legacyHome.sessionId)}
        >
          <History size={12} aria-hidden="true" />
          <span>Legacy phone chat</span>
        </button>
      ) : null}
    </div>
  );
}
