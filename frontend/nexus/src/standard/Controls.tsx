import { useEffect, useLayoutEffect, useRef, useState, type FormEvent } from 'react';
import { Search, X } from 'lucide-react';
import { ComposerLens, NewChat, RailFrame, SendButton, SessionButton } from '../chat/ChatSurface.tsx';
import { filterSessions, NO_FILTER } from '../chat/rail-helpers.ts';
import type { Thread } from '../gateway/standard.ts';

export function HistoryRail({ threads, id, busy, open }: {
  threads: Thread[]; id: string; busy: boolean; open: (id?: string) => void;
}) {
  const [search, setSearch] = useState(false);
  function closeSearch() { setQuery(''); setSearch(false); }
  const [query, setQuery] = useState('');
  const visible = filterSessions(threads, { ...NO_FILTER, query });
  return (
    <RailFrame actions={
      <button className="nx-rail-icon-button" aria-label="Search chats" aria-pressed={search}
        onClick={() => search ? closeSearch() : setSearch(true)}><Search size={16} /></button>
    }>
      {search && <label className="nx-rail-search">
        <input autoFocus type="search" value={query} onChange={e => setQuery(e.target.value)} aria-label="Search chats"
          placeholder="Search chats" onKeyDown={e => {
            if (e.key === 'Escape') { e.stopPropagation(); closeSearch(); }
          }} />
      </label>}
      <div className="nx-chat-rail-list nx-rail-list" aria-label="Conversation list">
        <NewChat disabled={busy} onNew={() => { closeSearch(); open(); }} />
        {visible.map(thread => {
          const active = id === thread.sessionId;
          return (
            <div className={`nx-chat-rail-item nx-rail-row${active ? ' nx-chat-rail-item-active' : ''}`} key={thread.sessionId}>
              <SessionButton session={thread} current={active} disabled={busy} onSelect={() => open(thread.sessionId)} />
            </div>
          );
        })}
        {query && !visible.length && <p className="nx-chat-rail-empty">No matching chats.</p>}
      </div>
    </RailFrame>
  );
}

export function TextComposer({ busy, text, setText, send }: {
  busy: boolean; text: string; setText: (s: string) => void; send: () => void;
}) {
  const textarea = useRef<HTMLTextAreaElement>(null);
  const locked = busy || !text.trim();
  useLayoutEffect(() => {
    const el = textarea.current!;
    el.style.height = 'auto';
    el.style.height = `${el.scrollHeight}px`;
  }, [text]);
  useEffect(() => { if (!busy) textarea.current?.focus(); }, [busy]);
  return (
    <div className="nx-chat-composer nb" data-typing={!!text}>
      <ComposerLens agentName="Jaeger" textarea={textarea} value={text} maxLength={4000} readOnly={busy}
        onChange={e => setText(e.target.value)} onKeyDown={e => {
          if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) {
            e.preventDefault();
            if (!locked) send();
          }
        }}>
        <SendButton disabled={locked} onSend={send} />
      </ComposerLens>
    </div>
  );
}

export function Account({ username, role = 'standard', memory, busy, notice, close, save, change }: {
  role: 'admin' | 'standard' | 'guest';
  username: string; memory: string; busy: boolean; notice: string; close: () => void;
  save: (value: string) => void; change: (value: string) => void;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  useEffect(() => { dialog.current!.showModal(); }, []);
  function submit(action: (value: string) => void) {
    return (event: FormEvent<HTMLFormElement>) => {
      event.preventDefault();
      if (!busy) action(String(new FormData(event.currentTarget).get('value')));
    };
  }
  return (
    <dialog className="standard-panel" ref={dialog} aria-label="Account" onCancel={e => {
      if (busy) e.preventDefault(); else close();
    }}>
      <header><h2>{username} · {role[0].toUpperCase() + role.slice(1)}</h2><button aria-label="Close" disabled={busy} onClick={close}><X size={18} /></button></header>
      {role === 'admin' && <a href="/web/members">Manage members</a>}
      {role !== 'guest' && <form onSubmit={submit(save)}>
        <label>What should Jaeger remember?<textarea rows={5} name="value" maxLength={1600} defaultValue={memory} readOnly={busy} /></label>
        <button type="submit" disabled={busy}>Save memory</button>
      </form>}
      <form onSubmit={submit(change)}>
        <label>New password · 14–128 characters<input name="value" type="password" autoComplete="new-password"
          required minLength={14} maxLength={128} readOnly={busy} /></label>
        <button type="submit" disabled={busy}>Change password and sign out</button>
      </form>
      <span role="status">{notice}</span>
    </dialog>
  );
}
