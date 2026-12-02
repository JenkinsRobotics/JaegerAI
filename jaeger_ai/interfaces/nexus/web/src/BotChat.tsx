import { useEffect, useRef, useState } from 'react';
import { RefreshCw, Send, Sparkles } from 'lucide-react';

export type BotPresence = 'working' | 'waiting' | 'idle';

export type BotContact = {
  bot_id: string;
  name: string;
  role: string;
  color: string;
  specialties: string[];
  presence: BotPresence;
  status_line: string;
  running_agent_id?: string;
  waiting_count: number;
  message_count: number;
  last_message?: string;
  last_activity_at?: number;
  pending_questions?: Array<{
    assignment_id: string;
    title: string;
    question: string;
    updated_at: number;
  }>;
};

type BotMessage = {
  id: number;
  role: string;
  content: string;
  created_at?: number;
  metadata?: Record<string, unknown>;
};

type BotAssignment = {
  assignment_id: string;
  title: string;
  status: string;
  question?: string;
  result?: string;
  updated_at?: number;
};

type BotThreadPayload = {
  ok: boolean;
  bot: { bot_id: string; name: string; role: string; color: string; specialties: string[] };
  session_id: string;
  messages: BotMessage[];
  assignments: BotAssignment[];
  running: { agent_id?: string; title?: string; status?: string } | null;
};

function fmtTime(ts?: number): string {
  if (!ts) return '';
  try {
    return new Date(ts * 1000).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
  } catch {
    return '';
  }
}

export function BotChat({ botId, onRefreshContacts }: { botId: string; onRefreshContacts?: () => void }) {
  const [thread, setThread] = useState<BotThreadPayload | null>(null);
  const [draft, setDraft] = useState('');
  const [mode, setMode] = useState<'work' | 'consult'>('work');
  const [sending, setSending] = useState(false);
  const [error, setError] = useState('');
  const endRef = useRef<HTMLDivElement | null>(null);
  const lastCount = useRef(0);

  const load = async (silent = false) => {
    try {
      const r = await fetch(`/v1/bots/${encodeURIComponent(botId)}/messages`);
      const data = await r.json();
      if (!r.ok || !data?.ok) {
        if (!silent) setError(data?.error || 'Could not load specialist thread.');
        return;
      }
      setThread(data as BotThreadPayload);
      setError('');
    } catch (e) {
      if (!silent) setError((e as Error).message || 'Network error');
    }
  };

  useEffect(() => {
    setThread(null);
    setError('');
    lastCount.current = 0;
    void load(false);
    const id = setInterval(() => void load(true), 2500);
    return () => clearInterval(id);
  }, [botId]);

  useEffect(() => {
    const count = thread?.messages?.length ?? 0;
    if (count > lastCount.current) {
      endRef.current?.scrollIntoView({ behavior: 'smooth', block: 'end' });
    }
    lastCount.current = count;
  }, [thread?.messages?.length]);

  const waitingAsg = (thread?.assignments || []).find(a => a.status === 'needs_person');
  const isWorking = Boolean(thread?.running);

  const send = async () => {
    const msg = draft.trim();
    if (!msg || sending) return;
    setSending(true);
    setError('');
    try {
      const r = await fetch(`/v1/bots/${encodeURIComponent(botId)}/chat`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          message: msg,
          mode,
          assignment_id: waitingAsg?.assignment_id || '',
        }),
      });
      const data = await r.json().catch(() => ({}));
      if (!r.ok || !data?.ok) {
        setError(data?.error || 'Failed to send message');
        return;
      }
      setDraft('');
      await load(true);
      onRefreshContacts?.();
    } catch (e) {
      setError((e as Error).message || 'Send failed');
    } finally {
      setSending(false);
    }
  };

  const bot = thread?.bot;
  const accent = bot?.color || '#6366f1';

  return (
    <div className="bot-dm">
      <header className="bot-dm-head">
        <div className="bot-dm-ident">
          <span className="bot-avatar" style={{ background: accent }} aria-hidden="true">
            {(bot?.name || botId).slice(0, 2).toUpperCase()}
          </span>
          <div>
            <div className="bot-dm-title">
              <strong>{bot?.name || `@${botId}`}</strong>
              <code>@{botId}</code>
              <span className={`bot-presence-pill ${waitingAsg ? 'waiting' : isWorking ? 'working' : 'idle'}`}>
                <i />
                {waitingAsg ? 'Waiting on you' : isWorking ? 'Working…' : 'Ready'}
              </span>
            </div>
            <div className="bot-dm-role">{bot?.role || 'Specialist worker'}</div>
          </div>
        </div>
        <div className="bot-dm-actions">
          <div className="bot-mode-toggle" role="group" aria-label="Dispatch mode">
            <button type="button" className={mode === 'work' ? 'active' : ''} onClick={() => setMode('work')} title="Execute work end-to-end with tools">
              Work
            </button>
            <button type="button" className={mode === 'consult' ? 'active' : ''} onClick={() => setMode('consult')} title="Read-only quick question or opinion">
              Consult
            </button>
          </div>
          <button type="button" className="ghost" onClick={() => void load(false)} title="Refresh thread">
            <RefreshCw size={14} aria-hidden="true" />
          </button>
        </div>
      </header>

      {waitingAsg ? (
        <div className="bot-question-banner" role="alert">
          <Sparkles size={15} aria-hidden="true" />
          <div>
            <strong>Waiting for your reply on {waitingAsg.title}</strong>
            <p>{waitingAsg.question || 'Reply below to unblock and resume this specialist.'}</p>
          </div>
        </div>
      ) : null}

      {thread?.assignments?.length ? (
        <div className="bot-asg-strip" aria-label="Recent assignments">
          {thread.assignments.slice(0, 4).map(a => (
            <span key={a.assignment_id} className={`bot-asg-chip st-${a.status}`} title={`${a.status}: ${a.title}`}>
              <b>{a.status.replace('_', ' ')}</b> {a.title.slice(0, 42)}
            </span>
          ))}
        </div>
      ) : null}

      <div className="bot-dm-messages">
        <div className="column">
          {!thread ? (
            <div className="bot-dm-empty">Loading direct thread with @{botId}…</div>
          ) : thread.messages.length === 0 ? (
            <div className="bot-dm-empty">
              <h4>Direct line to {bot?.name || `@${botId}`}</h4>
              <p>
                Message <code>@{botId}</code> directly to assign tasks, steer an active run, or ask a quick read-only question.
              </p>
              {bot?.specialties?.length ? (
                <div className="bot-spec-tags">
                  {bot.specialties.slice(0, 8).map(s => <span key={s}>{s}</span>)}
                </div>
              ) : null}
            </div>
          ) : (
            thread.messages.map(m => (
              <article key={m.id} className={`msg ${m.role === 'user' ? 'user' : 'agent'} bot-msg`}>
                <div className="text">{m.content}</div>
                <div className="bot-msg-meta">
                  <span>{m.role === 'user' ? 'You' : `@${botId}`}</span>
                  {m.created_at ? <time>{fmtTime(m.created_at)}</time> : null}
                </div>
              </article>
            ))
          )}
          {isWorking ? (
            <div className="bot-working-note">
              <span className="dot busy" aria-hidden="true" />
              <span>@{botId} is working on {thread?.running?.title || 'your request'}…</span>
            </div>
          ) : null}
          <div ref={endRef} />
        </div>
      </div>

      {error ? <div className="bot-dm-error">{error}</div> : null}

      <form
        className="bot-dm-composer"
        onSubmit={e => {
          e.preventDefault();
          void send();
        }}
      >
        <textarea
          rows={2}
          value={draft}
          onChange={e => setDraft(e.target.value)}
          placeholder={
            waitingAsg
              ? `Reply to unblock @${botId}…`
              : mode === 'consult'
                ? `Ask @${botId} a read-only question…`
                : `Message @${botId} directly…`
          }
          onKeyDown={e => {
            if (e.key === 'Enter' && !e.shiftKey) {
              e.preventDefault();
              void send();
            }
          }}
        />
        <button type="submit" className="primary bot-send-btn" disabled={sending || !draft.trim()}>
          <Send size={14} aria-hidden="true" />
          <span>{sending ? 'Sending…' : waitingAsg ? 'Reply & Resume' : 'Send'}</span>
        </button>
      </form>
    </div>
  );
}
