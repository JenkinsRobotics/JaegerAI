import { useEffect, useLayoutEffect, useRef, useState } from 'react';
import { Mic, RefreshCw, Send, Sparkles } from 'lucide-react';
import { checkVoiceTurn, speakAloud, transcribeOnly } from './agent';
import { cleanSpeechText, startVoiceConversation, type VoiceConversationHandle } from './voiceConversation';
import { voice } from './voice';
import { composerAction, spokenAction, type DispatchAction } from './dispatchActions';
import { ErrorBoundary, ReplyMarkdown, type ReplyVisual } from './ReplyMarkdown.tsx';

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
  metadata?: { visuals?: ReplyVisual[]; [key: string]: unknown };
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
  running: { agent_id?: string; assignment_id: string; title?: string; status?: string } | null;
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
  const [voiceStatus, setVoiceStatus] = useState('off');
  const [muted, setMuted] = useState(false);
  const [notice, setNotice] = useState('');
  const listRef = useRef<HTMLDivElement | null>(null);
  const lastCount = useRef(0);
  const isPinnedRef = useRef(true);
  const programmaticScrollRef = useRef(false);
  const userScrollUpRef = useRef(false);
  const lastScrollTopRef = useRef(0);
  const lastTouchYRef = useRef<number | null>(null);
  const [hasNewBelow, setHasNewBelow] = useState(false);
  const lastPayloadHashRef = useRef('');
  const pollAbortRef = useRef<AbortController | null>(null);
  const threadRef = useRef<BotThreadPayload | null>(null);
  const mounted = useRef(false);
  const micHandle = useRef<VoiceConversationHandle | null>(null);
  const voiceEpoch = useRef(0);
  const speechEpoch = useRef(0);
  const callActive = useRef(false);
  const voiceFloor = useRef(0);
  const talking = useRef(false);
  const speakerRef = useRef<ReturnType<typeof voice> | null>(null);
  speakerRef.current ??= voice();
  const submitRef = useRef<(action: DispatchAction, text: string, typed?: boolean) => Promise<void>>(async () => {});
  const busy = useRef(false);
  const retry = useRef<{ fingerprint: string; id: string } | null>(null);

  function endVoice() {
    callActive.current = false;
    voiceEpoch.current++;
    speechEpoch.current++;
    speakerRef.current?.stop();
    const handle = micHandle.current;
    micHandle.current = null;
    if (handle) void handle.stop();
    if (mounted.current) { setVoiceStatus('off'); setMuted(false); }
  }

  const load = async (silent = false, signal?: AbortSignal) => {
    try {
      const r = await fetch(`/v1/bots/${encodeURIComponent(botId)}/messages`, { signal });
      const data = await r.json();
      if (signal?.aborted) return;
      if (!r.ok || !data?.ok) {
        if (!silent) setError(data?.error || 'Could not load specialist thread.');
        return;
      }
      if (!mounted.current || data.bot?.bot_id !== botId) return;
      const hash = JSON.stringify(data);
      if (hash === lastPayloadHashRef.current) return;
      lastPayloadHashRef.current = hash;
      if (threadRef.current && threadRef.current.session_id !== data.session_id) endVoice();
      threadRef.current = data as BotThreadPayload;
      setThread(data as BotThreadPayload);
    } catch (e) {
      if ((e as Error)?.name === 'AbortError' || signal?.aborted) return;
      if (!silent) setError((e as Error).message || 'Network error');
    }
  };

  useEffect(() => {
    mounted.current = true;
    setThread(null);
    setError('');
    lastCount.current = 0;
    lastPayloadHashRef.current = '';
    isPinnedRef.current = true;
    userScrollUpRef.current = false;
    setHasNewBelow(false);
    const controller = new AbortController();
    pollAbortRef.current = controller;
    void load(false, controller.signal);
    const id = setInterval(() => {
      if (!document.hidden) void load(true, controller.signal);
    }, 2500);
    const onVisibility = () => {
      if (!document.hidden) void load(true, controller.signal);
    };
    document.addEventListener('visibilitychange', onVisibility);
    return () => {
      mounted.current = false;
      controller.abort();
      if (pollAbortRef.current === controller) pollAbortRef.current = null;
      document.removeEventListener('visibilitychange', onVisibility);
      endVoice();
      clearInterval(id);
    };
  }, [botId]);

  const jumpToBottom = () => {
    const el = listRef.current;
    isPinnedRef.current = true;
    userScrollUpRef.current = false;
    setHasNewBelow(false);
    if (!el) return;
    programmaticScrollRef.current = true;
    el.scrollTop = el.scrollHeight;
    lastScrollTopRef.current = el.scrollTop;
    requestAnimationFrame(() => { programmaticScrollRef.current = false; });
  };

  useLayoutEffect(() => {
    const count = thread?.messages?.length ?? 0;
    if (count > lastCount.current) {
      if (isPinnedRef.current) {
        jumpToBottom();
      } else {
        setHasNewBelow(true);
      }
    }
    lastCount.current = count;
  }, [thread?.messages?.length]);

  const waitingAsg = (thread?.assignments || []).find(a => ['needs_person', 'needs_input'].includes(a.status));
  const target = thread?.running || thread?.assignments.find(a => ['queued', 'resume', 'waiting', 'running'].includes(a.status));
  const isWorking = Boolean(target);
  const defaultAction = composerAction({ working: isWorking, waiting: Boolean(waitingAsg) }, Boolean(draft.trim()));

  const send = async (action: DispatchAction, text: string, typed = false) => {
    const current = threadRef.current;
    const msg = text.trim();
    if ((!msg && action !== 'stop') || busy.current || !current) return;
    const pending = current.assignments.find(a => ['needs_person', 'needs_input'].includes(a.status));
    const selected = current.running || current.assignments.find(a => ['queued', 'resume', 'waiting', 'running'].includes(a.status));
    const assignment = action === 'resume' ? pending?.assignment_id :
      action === 'steer' || action === 'stop' ? current.running?.assignment_id :
        action === 'queue' ? (selected?.assignment_id || pending?.assignment_id) : '';
    if (assignment === undefined) { setError('That assignment changed. Your draft is still here.'); return; }
    const fingerprint = JSON.stringify([current.session_id, action, assignment, mode, msg]);
    const id = retry.current?.fingerprint === fingerprint ? retry.current.id : crypto.randomUUID();
    retry.current = { fingerprint, id };
    busy.current = true;
    setSending(true);
    setError('');
    try {
      const r = await fetch(`/v1/bots/${encodeURIComponent(botId)}/chat`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          message: msg,
          mode,
          action,
          request_id: id,
          session_id: current.session_id,
          assignment_id: assignment,
          agent_id: current.running?.agent_id || '',
        }),
      });
      const data = await r.json().catch(() => ({}));
      if (!r.ok || !data?.ok) {
        setError(data?.error || 'Failed to send message');
        await load(true);
        return;
      }
      retry.current = null;
      if (typed) {
        setDraft(value => value.trim() === msg ? '' : value);
        isPinnedRef.current = true;
        userScrollUpRef.current = false;
      }
      const notices: Partial<Record<DispatchAction, string>> = { queue: 'Follow-up queued', steer: 'Steer sent', resume: 'Answer saved', stop: 'Stop requested' };
      setNotice(notices[action] || '');
      await load(true);
      onRefreshContacts?.();
    } catch (e) {
      setError((e as Error).message || 'Send failed');
    } finally {
      busy.current = false;
      setSending(false);
    }
  };
  submitRef.current = send;

  async function sayVoice(text: string, epoch: number) {
    const speech = ++speechEpoch.current;
    const cleaned = cleanSpeechText(text).slice(0, 700);
    if (!cleaned) return;
    try {
      const result = await speakAloud(cleaned);
      if (callActive.current && voiceEpoch.current === epoch && speechEpoch.current === speech && result.pcm) {
        speakerRef.current?.play(result.pcm, result.rate);
        setVoiceStatus('speaking');
        await speakerRef.current?.idle();
        if (callActive.current && voiceEpoch.current === epoch && speechEpoch.current === speech) setVoiceStatus('listening');
      }
    } catch {
      if (callActive.current && voiceEpoch.current === epoch) setError('Voice playback is unavailable. The transcript is still in this conversation.');
    }
  }

  async function startVoice() {
    if (!threadRef.current || callActive.current) return;
    const session = threadRef.current.session_id;
    voiceFloor.current = threadRef.current.messages.at(-1)?.id || 0;
    const epoch = ++voiceEpoch.current;
    callActive.current = true;
    setError('');
    setVoiceStatus('connecting');
    try {
      const handle = await startVoiceConversation({
        checkTurn: checkVoiceTurn,
        isSpeaking: () => Boolean(speakerRef.current?.playing()),
        isBusy: () => false,
        onBargeIn: () => { speechEpoch.current++; speakerRef.current?.stop(); },
        onVadState: state => { if (voiceEpoch.current === epoch && !speakerRef.current?.playing()) setVoiceStatus(state); },
        onUtterance: async pcm => {
          if (voiceEpoch.current !== epoch || talking.current) return;
          talking.current = true;
          try {
            const heard = await transcribeOnly(pcm);
            const current = threadRef.current;
            if (!heard || !current || current.session_id !== session || voiceEpoch.current !== epoch) return;
            const active = Boolean(current.running || current.assignments.some(a => ['queued', 'resume', 'waiting', 'running'].includes(a.status)));
            const waiting = current.assignments.some(a => ['needs_person', 'needs_input'].includes(a.status));
            const action = spokenAction(heard, { working: active, waiting });
            if (action === 'clarify') {
              setDraft(d => d || heard);
              const question = /^\s*(?:stop|cancel)\b/i.test(heard) ? 'Use Stop work to confirm cancellation.'
                : waiting ? 'Should this answer the waiting assignment, or is it a separate task?'
                  : active ? 'Should I queue that as a follow-up or steer the current work?' : 'There is no running assignment. Do you want me to start a new one?';
              setNotice(question);
              void sayVoice(question, epoch);
            } else if (busy.current) {
              setDraft(d => d ? d + '\n' + heard : heard);
              setNotice('Your spoken follow-up is in the draft.');
            } else await submitRef.current(action, heard);
          } catch (err) {
            if (voiceEpoch.current === epoch) setError((err as Error).message || 'Could not transcribe that utterance.');
          } finally {
            if (voiceEpoch.current === epoch) talking.current = false;
          }
        },
      });
      if (voiceEpoch.current !== epoch) { await handle.stop(); return; }
      micHandle.current = handle;
    } catch (err) {
      if (voiceEpoch.current === epoch) { endVoice(); setError('Microphone unavailable. ' + (err as Error).message); }
    }
  }

  useEffect(() => {
    if (!callActive.current || !thread) return;
    const messages = thread.messages.filter(m => m.id > voiceFloor.current);
    if (!messages.length) return;
    voiceFloor.current = messages.at(-1)!.id;
    const spoken = messages.filter(m => m.role === 'assistant' &&
      !m.metadata?.steer_request_id && m.content !== 'Steer sent' && m.metadata?.activity !== true);
    if (spoken.length && !talking.current) void sayVoice(spoken.at(-1)!.content, voiceEpoch.current);
    else if (spoken.length) {
      const epoch = voiceEpoch.current;
      const timer = setTimeout(() => { if (callActive.current && voiceEpoch.current === epoch) void sayVoice(spoken.at(-1)!.content, epoch); }, 220);
      return () => clearTimeout(timer);
    }
  }, [thread]);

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
          <button type="button" className="ghost" onClick={() => void load(false, pollAbortRef.current?.signal)} title="Refresh thread">
            <RefreshCw size={14} aria-hidden="true" />
          </button>
          {thread?.running && <button type="button" className="ghost" disabled={sending} onClick={() => void send('stop', '')}>Stop work</button>}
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

      <div
        className="bot-dm-messages"
        ref={listRef}
        onWheel={e => {
          if (e.deltaY < 0) { programmaticScrollRef.current = false; userScrollUpRef.current = true; }
          else if (e.deltaY > 0) { userScrollUpRef.current = false; }
        }}
        onTouchStart={e => { lastTouchYRef.current = e.touches[0]?.clientY ?? null; }}
        onTouchMove={e => {
          const y = e.touches[0]?.clientY;
          if (y !== undefined && lastTouchYRef.current !== null) {
            if (y > lastTouchYRef.current + 2) { programmaticScrollRef.current = false; userScrollUpRef.current = true; }
            else if (y < lastTouchYRef.current - 2) { userScrollUpRef.current = false; }
          }
          if (y !== undefined) lastTouchYRef.current = y;
        }}
        onKeyDown={e => {
          if (e.key === 'ArrowUp' || e.key === 'PageUp' || e.key === 'Home') {
            programmaticScrollRef.current = false;
            userScrollUpRef.current = true;
          }
        }}
        onScroll={({ currentTarget: el }) => {
          if (programmaticScrollRef.current) {
            lastScrollTopRef.current = el.scrollTop;
            return;
          }
          const prevTop = lastScrollTopRef.current;
          const nextTop = el.scrollTop;
          lastScrollTopRef.current = nextTop;
          const scrolledUp = nextTop < prevTop - 1;
          const distFromBottom = el.scrollHeight - el.clientHeight - nextTop;
          const nearBottom = distFromBottom <= 32;
          if ((userScrollUpRef.current && scrolledUp && distFromBottom > 4) || (scrolledUp && !nearBottom)) {
            isPinnedRef.current = false;
          } else if (nearBottom && !userScrollUpRef.current) {
            isPinnedRef.current = true;
            setHasNewBelow(false);
          }
        }}
      >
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
            thread.messages.map((m, idx) => {
              const visuals = Array.isArray(m.metadata?.visuals) ? (m.metadata.visuals as ReplyVisual[]) : undefined;
              return (
                <ErrorBoundary key={m.id ?? `bot-msg-${idx}`} label="Specialist message">
                  <article className={`msg ${m.role === 'user' ? 'user' : 'agent'} bot-msg`}>
                    {m.role === 'user' ? (
                      <div className="text">{m.content}</div>
                    ) : (
                      <div className="reply-content">
                        <ReplyMarkdown text={m.content} streaming={false} visuals={visuals} messageKey={`bot-${botId}-${m.id ?? idx}`} />
                      </div>
                    )}
                    <div className="bot-msg-meta">
                      <span>{m.role === 'user' ? 'You' : `@${botId}`}</span>
                      {m.created_at ? <time>{fmtTime(m.created_at)}</time> : null}
                    </div>
                  </article>
                </ErrorBoundary>
              );
            })
          )}
          {isWorking ? (
            <div className="bot-working-note">
              <span className="dot busy" aria-hidden="true" />
              <span>@{botId} is working on {thread?.running?.title || 'your request'}…</span>
            </div>
          ) : null}
          {hasNewBelow ? (
            <button type="button" className="ghost" style={{ position: 'sticky', bottom: 8, alignSelf: 'flex-end' }} onClick={jumpToBottom}>
              Jump to latest
            </button>
          ) : null}
        </div>
      </div>

      {error ? <div className="bot-dm-error" role="alert">{error}</div> : null}
      {notice && <div className="bot-dm-notice" role="status">{notice}</div>}
      {voiceStatus !== 'off' && <div className="bot-dm-voice">
        <span role="status">{muted ? 'Muted' : ({ connecting: 'Connecting', hearing: 'Hearing you', speaking: 'Speaking' }[voiceStatus] || 'Listening')}</span>
        <button type="button" className="ghost" disabled={voiceStatus === 'connecting'} onClick={() => {
          micHandle.current?.setMuted(!muted); setMuted(!muted);
        }}>{muted ? 'Unmute' : 'Mute'}</button>
        <button type="button" className="ghost" onClick={endVoice}>End Voice</button>
      </div>}

      <form
        className="bot-dm-composer"
        onSubmit={e => {
          e.preventDefault();
          if (defaultAction !== 'voice') void send(defaultAction, draft, true);
        }}
      >
        <textarea
          rows={2}
          aria-label={`Message @${botId}`}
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
            if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) {
              e.preventDefault();
              if (defaultAction !== 'voice') void send(defaultAction, draft, true);
            }
          }}
        />
        {defaultAction === 'voice' ? voiceStatus === 'off' && <button type="button" className="primary bot-send-btn" disabled={!thread} onClick={() => void startVoice()}>
          <Mic size={14} aria-hidden="true" /> Start Voice
        </button> : <>
          <button type="submit" className="primary bot-send-btn" disabled={sending || !thread}>
            <Send size={14} aria-hidden="true" />
            <span>{defaultAction === 'resume' ? 'Reply & Resume' : defaultAction === 'queue' ? 'Queue' : 'Send'}</span>
          </button>
          {defaultAction === 'queue' && thread?.running && <button type="button" className="ghost" disabled={sending} onClick={() => void send('steer', draft, true)}>Steer</button>}
        </>}
      </form>
    </div>
  );
}
