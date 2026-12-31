// Hermes-faithful "Start a new session" / "New Group" unified bottom sheet.
// Single tap on an agent starts a new direct session; tapping the top-right Users button
// switches the same sheet into multi-select New Group mode with circular checkmarks.
import { useEffect, useMemo, useState } from 'react';
import { createPortal } from 'react-dom';
import { Check, Search, Users } from 'lucide-react';
import { AgentBlobAvatar } from './AgentBlobAvatar.tsx';

export interface SheetAgentOption {
  id: string;
  name: string;
  subtitle: string;
  isLead?: boolean;
}

export interface NewSessionSheetProps {
  open: boolean;
  initialMode: 'direct' | 'group';
  agents: SheetAgentOption[];
  busy: boolean;
  canCreateGroup: boolean;
  onClose: () => void;
  onSelectDirect: (agent: SheetAgentOption) => Promise<void> | void;
  onCreateGroup: (ids: string[], title: string) => Promise<void>;
}

export function NewSessionSheet({
  open,
  initialMode,
  agents,
  busy,
  canCreateGroup,
  onClose,
  onSelectDirect,
  onCreateGroup,
}: NewSessionSheetProps) {
  const [mode, setMode] = useState<'direct' | 'group'>(initialMode);
  const [query, setQuery] = useState('');
  const [selectedIds, setSelectedIds] = useState<string[]>([]);
  const [groupName, setGroupName] = useState('');

  useEffect(() => {
    if (!open) return;
    setMode(initialMode);
    setQuery('');
    setSelectedIds(initialMode === 'group' && agents.length === 2 ? agents.map((a) => a.id) : []);
    setGroupName('');
  }, [open, initialMode, agents]);

  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        e.stopPropagation();
        onClose();
      }
    };
    window.addEventListener('keydown', onKey, true);
    return () => window.removeEventListener('keydown', onKey, true);
  }, [open, onClose]);

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return agents;
    return agents.filter(
      (a) => a.name.toLowerCase().includes(q) || a.subtitle.toLowerCase().includes(q) || a.id.toLowerCase().includes(q),
    );
  }, [agents, query]);

  if (!open) return null;

  const isGroup = mode === 'group';
  const toggleAgent = (id: string) => {
    setSelectedIds((prev) => (prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id]));
  };

  const selectedNames = selectedIds
    .map((id) => agents.find((a) => a.id === id)?.name)
    .filter((n): n is string => Boolean(n));
  const fallbackName = selectedNames.length === 2 ? selectedNames.join(' & ') : 'Group chat';
  const canSubmitGroup = !busy && selectedIds.length >= 2;

  const handleSubmitGroup = async () => {
    if (!canSubmitGroup) return;
    await onCreateGroup(selectedIds, groupName.trim() || fallbackName);
  };

  const sheetContent = (
    <div
      className="jg-new-sheet-backdrop"
      role="presentation"
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div
        className="jg-new-sheet"
        role="dialog"
        aria-modal="true"
        aria-label={isGroup ? 'New Group' : 'Start a new session'}
      >
        <div className="jg-new-sheet-grabber" aria-hidden="true" />

        <div className="jg-new-sheet-head">
          <h2 className="jg-new-sheet-title">{isGroup ? 'New Group' : 'Start a new session'}</h2>
          {canCreateGroup ? (
            <button
              type="button"
              className={'jg-new-sheet-mode-btn' + (isGroup ? ' jg-new-sheet-mode-btn--active' : '')}
              aria-pressed={isGroup}
              aria-label={isGroup ? 'Switch to single agent session' : 'Switch to New Group'}
              title={isGroup ? 'Single agent session' : 'New Group'}
              onClick={() => {
                const next = isGroup ? 'direct' : 'group';
                setMode(next);
                if (next === 'group' && selectedIds.length === 0 && agents.length === 2) {
                  setSelectedIds(agents.map((a) => a.id));
                }
              }}
            >
              <Users size={17} strokeWidth={1.8} aria-hidden="true" />
            </button>
          ) : null}
        </div>

        <label className="jg-new-sheet-search">
          <Search size={15} aria-hidden="true" />
          <input
            type="search"
            value={query}
            placeholder="Search agents"
            aria-label="Search agents"
            onChange={(e) => setQuery(e.target.value)}
          />
        </label>

        <div className="jg-new-sheet-list" role={isGroup ? 'group' : 'listbox'} aria-label="Agents">
          {filtered.map((agent) => {
            const checked = selectedIds.includes(agent.id);
            return (
              <button
                key={agent.id}
                type="button"
                className="jg-new-sheet-row"
                disabled={busy}
                aria-pressed={isGroup ? checked : undefined}
                onClick={() => {
                  if (isGroup) {
                    toggleAgent(agent.id);
                  } else {
                    void onSelectDirect(agent);
                  }
                }}
              >
                <span className="jg-new-sheet-avatar">
                  <AgentBlobAvatar agentId={agent.id} name={agent.name} isPrimary={agent.isLead} size={34} />
                </span>
                <span className="jg-new-sheet-info">
                  <span className="jg-new-sheet-name">{agent.name}</span>
                  <span className="jg-new-sheet-sub">{agent.subtitle}</span>
                </span>
                {isGroup ? (
                  <span className={'jg-new-sheet-check' + (checked ? ' jg-new-sheet-check--checked' : '')} aria-hidden="true">
                    {checked ? <Check size={13} strokeWidth={2.6} /> : null}
                  </span>
                ) : null}
              </button>
            );
          })}
          {filtered.length === 0 ? (
            <p className="jg-new-sheet-empty">No matching agents.</p>
          ) : null}
        </div>

        {isGroup ? (
          <div className="jg-new-sheet-footer">
            <input
              type="text"
              className="jg-new-sheet-name-input"
              value={groupName}
              placeholder={fallbackName}
              aria-label="Group name"
              onChange={(e) => setGroupName(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Enter' && canSubmitGroup) {
                  e.preventDefault();
                  void handleSubmitGroup();
                }
              }}
            />
            <button
              type="button"
              className="jg-new-sheet-create-btn"
              disabled={!canSubmitGroup}
              onClick={() => void handleSubmitGroup()}
            >
              {busy ? 'Creating…' : 'Create group'}
            </button>
          </div>
        ) : null}
      </div>
    </div>
  );

  if (typeof document !== 'undefined' && document.body) {
    return createPortal(sheetContent, document.body);
  }
  return sheetContent;
}
