// Stateless Nexus controls. Both builds supply capabilities through slots; importing these
// views never initializes voice, gateway discovery, agent menus, or the persistent draft store.
import type { ComponentPropsWithoutRef, ReactNode, RefObject } from 'react';
import { ArrowUp, GitBranch, MessageSquare, Pin } from 'lucide-react';
import { relativeTime } from './format.ts';
import { formatWorktreeChip } from './rail-helpers.ts';

export function RailFrame({ actions, children }: { actions?: ReactNode; children: ReactNode }) {
  return (
    <aside className="nx-chat-rail nx-rail" aria-label="Chats">
      <div className="nx-chat-rail-head nx-rail-head">
        <h1 className="nx-chat-rail-heading nx-rail-wordmark">Chats</h1>
        <div className="nx-rail-head-actions">{actions}</div>
      </div>
      {children}
    </aside>
  );
}

const MAC = typeof navigator !== 'undefined' && /Mac|iPhone|iPad/.test(navigator.platform);
export function NewChat({ onNew, disabled, children, shortcuts, expanded }: {
  onNew: () => void; disabled: boolean; children?: ReactNode; shortcuts?: boolean; expanded?: boolean;
}) {
  return (
    <div className="nx-chat-new nx-rail-new" role="group" aria-label="New chat">
      <button type="button" className="nx-rail-new-main" aria-expanded={expanded} onClick={onNew} disabled={disabled}
        title={shortcuts ? 'New chat (⌃⌘N / Ctrl+K)' : 'New chat'}>
        <MessageSquare size={16} className="nx-rail-new-icon" />
        <span className="nx-rail-new-label">New chat</span>
        {expanded !== undefined && <span aria-hidden="true">{expanded ? '▴' : '▾'}</span>}
        {shortcuts && <span className="nx-rail-keys" aria-hidden="true">
          {MAC ? <><kbd>⌃</kbd><kbd>⌘</kbd><kbd>N</kbd></> : <><kbd>Ctrl</kbd><kbd>K</kbd></>}
        </span>}
      </button>
      {children}
    </div>
  );
}

export function SessionButton({ session, running, needsInput, current, disabled, onSelect }: {
  session: { title: string; updatedAt: number; pinned?: boolean; worktree?: string | null };
  running?: boolean; needsInput?: boolean; current?: boolean; disabled?: boolean; onSelect: () => void;
}) {
  const chip = formatWorktreeChip(session.worktree);
  return (
    <button type="button" className="nx-chat-rail-select" onClick={onSelect} title={session.title}
      aria-current={current} disabled={disabled}>
      {session.pinned ? <Pin size={12} className="nx-chat-rail-pin-badge" aria-label="Pinned" /> : null}
      <span className="nx-chat-rail-title">{session.title || 'Untitled'}</span>
      {chip ? (
        <span className="nx-session-wt" title={`Worktree: ${session.worktree}`}>
          <GitBranch size={10} aria-hidden="true" />
          {chip}
        </span>
      ) : null}
      {needsInput ? (
        <span className="nx-needs-input-pill" aria-label="Session needs input">Input</span>
      ) : running ? (
        <span className="nx-run-dots" aria-label="Running session">{Array.from({length:8},(_,i)=><i key={i} style={{"--dot":i} as React.CSSProperties} />)}</span>
      ) : (
        <span className="nx-chat-rail-time">{relativeTime(session.updatedAt)}</span>
      )}
    </button>
  );
}

export function ComposerLens({ leading, children, voice, streaming, textarea, agentName, ...input }: {
  leading?: ReactNode; children: ReactNode; voice?: boolean; streaming?: boolean;
  textarea: RefObject<HTMLTextAreaElement>; agentName: string;
} & ComponentPropsWithoutRef<'textarea'>) {
  return (
    <div className="nx-chat-composer-row composer-lens jg-glass-material jg-optical-lens"
      data-slot="composer-surface" data-voice={voice || undefined} data-streaming={streaming || undefined}>
      {leading}
      <textarea ref={textarea} className="nx-chat-input" aria-label={`Message ${agentName}`} rows={1}
        placeholder={`Ask ${agentName}…`} {...input} />
      <div className="nx-chat-composer-controls">{children}</div>
    </div>
  );
}

export function SendButton({ disabled, onSend }: { disabled: boolean; onSend: () => void }) {
  return (
    <button aria-label="Send" title="Send (Enter)" className="nx-chat-send" disabled={disabled} onClick={onSend}>
      <ArrowUp size={18} />
    </button>
  );
}
