// The chat, copied from Omni's screen (replies on the left, the person's in a soft block on the right,
// tool calls folded under a reply, one composer at the bottom) and fitted to the Gateway, which takes text only.
// Swift counterparts here: files.pick (＋), clipboard.read with ClipboardPreview, mic.start/stop, tts.speak (Read aloud).
import { Fragment, useEffect, useLayoutEffect, useRef, useState } from 'react';
import { Check, Copy, Loader2, Square, Volume2 } from 'lucide-react';
import type { Chat as ChatState, Message } from './chat.ts';
import { useMemo } from 'react';
import { TopicRail } from './TopicRail.tsx';
import { topicStretches } from './topics.ts';
import { ComposerControls } from './ComposerControls.tsx';
import { RunControls, useRunState } from "./RunControls";
import { steer, act, composerRequest, type Clip } from './agent.ts';
import { FileChanges } from './FileChanges.tsx';
import { ICONS } from './app-shell/icons.js';
import { ReplyMarkdown } from './ReplyMarkdown.tsx';

type Props = {
  clearReference?: (value:null) => void; reference?: {url:string;request:number} | null; name: string; chat: ChatState; suggestions: string[]; mic: boolean; compact?: boolean;
  historyReady?: boolean;
  topic?: {key: number; start: number} | null; topicPending?: boolean; topicError?: string;
  chatJump?: {messageId: number; request: number} | null; onChatJumpHandled?: (value: null) => void;
  coachingDraft?: string | null; clearCoachingDraft?: (value: null) => void;
  run: ReturnType<typeof useRunState>; stopNotice?: string; pendingPics?: string[]; onDropPic?: (i: number) => void;
  onSend: (text: string, pics?: string[]) => Promise<unknown>; onStop: () => void; onMic: () => void; onFile: (f: File) => void;
  onReadAloud?: (text: string) => Promise<void>; onStopRead?: () => void;
};

function Tools({ m }: { m: Message }) {
  if (!m.tools.length) return null;
  const latest = m.tools[m.tools.length - 1];
  const labels = { running: 'Running', completed: 'Completed', failed: 'Failed', unconfirmed: 'Outcome unknown' };
  const label = latest.phase ? `${labels[latest.phase]} · ${latest.name}` : latest.name;
  return (
    <details className="tools">
      <summary className="activity-heading">{m.open ? label : 'Activity'} · {m.tools.length} {m.tools.length === 1 ? 'step' : 'steps'}</summary>
      <ul>{m.tools.map((t, i) => {
        if (t.thinking) return <li key={i}><details className="reason-step">
          <summary>Reasoning</summary><pre>{t.detail}</pre>
        </details></li>;
        const icon = /file|directory/.test(t.name) ? 'folder' : /browser|search/.test(t.name) ? 'link' : 'tools';
        const row = <>
          <span className="step-icon" aria-hidden="true" dangerouslySetInnerHTML={{ __html: ICONS[icon] }} />
          <strong>{t.name}</strong>
          <small data-phase={t.phase}>{t.phase && labels[t.phase]}{typeof t.durationMs === 'number' && ` · ${t.durationMs}ms`}</small>
        </>;
        return <li key={t.callId || i}>{t.detail || t.result ? <details className="tool-step">
          <summary className="tool-line">{row}</summary>
          {t.detail && <pre>{t.detail}</pre>}{t.result && <pre>{t.result}</pre>}
        </details> : <div className="tool-line">{row}</div>}</li>;
      })}</ul>
    </details>
  );
}

// Voice tags ([laugh], [sigh]…) are for her voice (Kokoro 0.14.0 plays a recorded laugh); the chat shows the words only.
const shown = (t: string) => t.replace(/\s*\[(laugh|laughs|chuckle|giggle|sigh|gasp)\]\s*/gi, ' ').trim();

function Reply({ m, index, onReadAloud, onStopRead }: { m: Message; index: number; onReadAloud?: (text: string) => Promise<void>; onStopRead?: () => void }) {
  const [copied, setCopied] = useState(false);
  const [readState, setReadState] = useState<'idle' | 'loading' | 'playing'>('idle');
  const [readErr, setReadErr] = useState('');
  const copy = () => act('clipboard.write', m.text).then(() => { setCopied(true); setTimeout(() => setCopied(false), 1200); });
  const speak = async () => {
    if (readState !== 'idle') {
      onStopRead?.();
      setReadState('idle');
      return;
    }
    if (!onReadAloud) return;
    setReadErr('');
    setReadState('loading');
    try {
      const playing = onReadAloud(shown(m.text));
      setReadState('playing');
      await playing;
    } catch (err) {
      setReadErr((err as Error).message || 'Neural voice unavailable');
      setTimeout(() => setReadErr(''), 5000);
    } finally {
      setReadState('idle');
    }
  };
  return (
    <div className="msg agent" data-log-index={index}>
      <Tools m={m} />
      {m.text ? <div className="reply-content">
        <ReplyMarkdown text={shown(m.text)} streaming={m.open} />
        {m.open ? <span className="caret" aria-hidden="true" /> : null}
      </div> : null}
      {!m.open && <FileChanges tools={m.tools} />}
      {!m.open && m.text ? <div className="reply-row">
        <button type="button" className="copy" title="Copy reply" onClick={copy}>
          {copied ? <Check size={14} aria-hidden="true" /> : <Copy size={14} aria-hidden="true" />}
          <span>{copied ? 'Copied' : 'Copy'}</span>
        </button>
        {onReadAloud ? <button type="button" className={`copy${readState !== 'idle' ? ' active' : ''}`} title="Read aloud with Kokoro neural voice" onClick={() => void speak()}>
          {readState === 'loading'
            ? <Loader2 size={14} className="spin" aria-hidden="true" />
            : readState === 'playing'
              ? <Square size={12} aria-hidden="true" />
              : <Volume2 size={14} aria-hidden="true" />}
          <span>{readState === 'loading' ? 'Generating…' : readState === 'playing' ? 'Stop' : 'Read'}</span>
        </button> : null}
        {readErr ? <small className="dim">{readErr}</small> : null}
      </div> : null}
    </div>
  );
}

// ClipboardPreview: text only after an explicit read, shown before it goes anywhere, refused above the limit.
function ClipboardPreview({ onUse, onClose }: { onUse: (t: string) => void; onClose: () => void }) {
  const [clip, setClip] = useState<Clip | null>(null), [err, setErr] = useState('');
  useEffect(() => { act('clipboard.read').then(setClip, e => setErr(String(e.message || e))); }, []);
  const text = clip?.state === 'text_available' ? clip.text ?? '' : '';
  return (
    <div className="clip">
      <div className="clip-head"><b>Clipboard</b><span className="dim">{clip ? `${clip.state.replaceAll('_', ' ')} · max ${Math.round(clip.max_bytes / 1000)} kB` : err || 'Reading…'}</span></div>
      {text ? <pre>{text.length > 1200 ? `${text.slice(0, 1200)}…` : text}</pre> : null}
      <div className="camera-row">
        <button className="ghost" disabled={!text} onClick={() => onUse(text)}>Insert</button>
        <button className="ghost" onClick={onClose}>Close</button>
      </div>
    </div>
  );
}

export function Chat({ reference, clearReference, name, chat, suggestions, mic, compact, historyReady = true, run, topic, topicPending, topicError, chatJump, onChatJumpHandled, coachingDraft, clearCoachingDraft, stopNotice, pendingPics = [], onDropPic, onSend, onStop, onMic, onFile, onReadAloud, onStopRead }: Props) {
  const [draft, setDraft] = useState(''), [clip, setClip] = useState(false), [drop, setDrop] = useState(false);
  const pick = useRef<HTMLInputElement>(null), list = useRef<HTMLDivElement>(null), box = useRef<HTMLTextAreaElement>(null);
  useEffect(() => {
    if (reference) { setDraft(d => (d ? d + ' ' : '') + reference.url); clearReference?.(null); box.current?.focus(); }
  }, [reference, clearReference]);
  useEffect(() => {
    if (!coachingDraft) return;
    setDraft(current => current ? current + '\n\n' + coachingDraft : coachingDraft);
    clearCoachingDraft?.(null);
    box.current?.focus();
  }, [coachingDraft, clearCoachingDraft]);
  const follow = useRef(true);
  const [olderCount, setOlderCount] = useState(0);
  const [revealedKey, setRevealedKey] = useState<number>();
  const topicStart = topic?.start ?? 0;
  const earlierHidden = Boolean(topic && topicStart > 0 && revealedKey !== topic.key);
  const topicEmpty = chat.messages.length === topicStart;
  const restoreAnchor = useRef<{index:number; top:number} | null>(null);
  const jumpPending = useRef<number | null>(null);
  const historyCount = useMemo(() => {
    const liveStart = chat.messages.findIndex(m => m.id === undefined);
    return liveStart < 0 ? chat.messages.length : liveStart;
  }, [chat.messages.length, chat.messages[0]]);
  const pagedStart = Math.max(0, historyCount - 60 - olderCount);
  const start = compact ? Math.max(0, chat.messages.length - 2)
    : earlierHidden ? Math.max(topicStart, pagedStart) : pagedStart;
  useLayoutEffect(() => {
    follow.current = true;
    restoreAnchor.current = null;
    jumpPending.current = null;
    setOlderCount(0);
    if (list.current) list.current.scrollTop = list.current.scrollHeight;
  }, [topic?.key]);
  useLayoutEffect(() => {
    const viewport = list.current;
    if (!viewport) return;
    const pending = jumpPending.current;
    const saved = restoreAnchor.current;
    if (pending === null && !saved) return;
    const anchor = viewport.querySelector<HTMLElement>(`[data-log-index="${pending ?? saved?.index}"]`);
    if (anchor) viewport.scrollTop += anchor.getBoundingClientRect().top - (pending === null ? saved!.top : viewport.getBoundingClientRect().top + 12);
    restoreAnchor.current = null;
    jumpPending.current = null;
  }, [start]);
  const [model, setModel] = useState(''), [suggestion, setSuggestion] = useState('');
  const last = chat.messages.at(-1);
  const reply = !topicEmpty && !chat.busy && last?.role === 'assistant' ? last.text.slice(-1600) : '';
  useEffect(() => {
    setSuggestion('');
    if (!reply || !model || localStorage.getItem('jaeger.webui.predictions') === 'off') return;
    let current = true;
    const timer = setTimeout(() => {
      composerRequest('suggest', {reply, model}).then(data => {
        const result = data.responses?.[0];
        const text = result?.content?.trim();
        if (current && result.ok && text && text.length <= 240) setSuggestion(text);
      }).catch(() => {});
    }, 700);
    return () => { current = false; clearTimeout(timer); };
  }, [reply, model]);
  const hint = !topicEmpty && !draft && !pendingPics.length && !mic && !chat.busy ? suggestion : '';
  const accept = () => { setDraft(hint); box.current?.focus(); };
  useLayoutEffect(() => {
    if (!chat.messages.length) follow.current = true;
    if (follow.current && list.current) list.current.scrollTop = list.current.scrollHeight;
  }, [chat.messages]);
  useEffect(() => { const t = box.current; if (t) { t.style.height = 'auto'; t.style.height = `${Math.min(t.scrollHeight, 200)}px`; } }, [draft]);
  useEffect(() => { if (compact) box.current?.focus(); }, [compact]);
  const add = (files: FileList | null) => Array.from(files ?? []).forEach(async f => {
    if (f.type.startsWith('text/') || /\.(md|txt|json|csv|py|ts|tsx|js|swift|yaml|yml|toml|log)$/i.test(f.name)) {
      const body = (await f.text()).slice(0, 20000);
      setDraft(d => `${d}${d ? '\n\n' : ''}${f.name}:\n${body}`);
    } else onFile(f);
  });

  const working = chat.busy || run.active;
  const [sendError, setSendError] = useState('');
  const [receipt, setReceipt] = useState('');
  useEffect(() => { if (!working) setReceipt(''); }, [working]);
  const submitting = useRef(false);
  const send = async (text = draft, redirect = false) => {
    if (!text.trim() || topicPending) return;
    follow.current = true;
    if (submitting.current) return;
    submitting.current = true;
    setSendError('');
    try {
      if (redirect && !/^\/goal(?:\s|$)/i.test(text.trim())) {
        const result = await steer(text.trim());
        setSendError('');
        setReceipt(result.steered ? 'Direction sent to the current run' : 'Sent as a new turn');
      } else await onSend(text.trim());
      setDraft(current => current === text ? '' : current);
      run.refresh();
    } catch (error) { setSendError((error as Error).message); }
    finally { submitting.current = false; }
  };
  // User prompts are immutable during a reply; streaming tokens should not rebuild the timeline.
  const topics = useMemo(() => topicStretches(chat.messages), [chat.messages.length, chat.messages[0]]);
  function revealEarlier() {
    if (!topic) return;
    follow.current = false;
    setOlderCount(count => Math.max(count, historyCount - topicStart + 1));
    setRevealedKey(topic.key);
  }
  function jumpToTurn(index: number) {
    const viewport = list.current;
    if (index < start) {
      if (earlierHidden && index < topicStart) revealEarlier();
      jumpPending.current = index;
      follow.current = false;
      setOlderCount(historyCount - index);
      return;
    }
    const anchor = viewport?.querySelector<HTMLElement>(`[data-turn="${index}"]`);
    if (!viewport || !anchor) return;
    follow.current = false;
    viewport.scrollTop += anchor.getBoundingClientRect().top - viewport.getBoundingClientRect().top - 12;
  }
  const handledJump = useRef<number>();
  useEffect(() => {
    if (!chatJump || handledJump.current === chatJump.request) return;
    const index = chat.messages.findIndex(message => message.id === chatJump.messageId && message.role === 'user');
    if (index < 0) return;
    handledJump.current = chatJump.request;
    jumpToTurn(index);
    onChatJumpHandled?.(null);
  }, [chatJump, chat.messages]);
  const waiting = chat.busy && !chat.messages.some(m => m.role === 'assistant' && m.open && (m.text || m.tools.length));
  const shown = chat.messages.slice(start);

  return (
    <div className={`chat ${compact ? 'compact' : ''}`}>
      <div className="log-viewport">
      {!compact && <TopicRail topics={topics} list={list} jump={jumpToTurn} />}
      <div className="messages" ref={list} onWheel={event => {
        if (earlierHidden && start === topicStart && event.deltaY < 0 && event.currentTarget.scrollTop <= 1) revealEarlier();
      }} onScroll={({ currentTarget: el }) => {
        follow.current = el.scrollHeight - el.clientHeight - el.scrollTop <= 48;
        if (!compact && start > (earlierHidden ? topicStart : 0) && el.scrollTop <= 32 &&
            !restoreAnchor.current && jumpPending.current === null) {
          const first = el.querySelector<HTMLElement>('[data-log-index]');
          if (first) {
            restoreAnchor.current = {index:start, top:first.getBoundingClientRect().top};
            setOlderCount(n => n + 60);
          }
        }
      }}>
        <div className="column">
          {earlierHidden && <button type="button" className="ghost show-earlier" onClick={revealEarlier}>↑ Show earlier messages</button>}
          {shown.map((m, i) => <Fragment key={start+i}>
            {topic && !earlierHidden && start+i === topicStart && topicStart > 0 &&
              <div className="topic-divider">New topic</div>}
            {m.role === 'user' ? <div data-log-index={start+i} data-turn={start+i} className="msg user">
              {m.pics?.length ? <div className="pics">{m.pics.map((p, k) => <img key={k} src={p} alt="attached" />)}</div> : null}
              <div className="text">{m.text}</div>
            </div>
            : m.role === 'note' ? <div data-log-index={start+i} className="msg note">{m.text}</div>
            : <Reply index={start+i} m={m} onReadAloud={onReadAloud} onStopRead={onStopRead} />}
          </Fragment>)}
          {!historyReady && !compact ? (
            <div className="hello restoring" role="status">
              <h2>Restoring conversation…</h2>
              <p>Your continuous Jaeger log will appear here.</p>
            </div>
          ) : topicEmpty && !compact && (
            <div className="hello">
              <h2>Talk with {name}</h2>
              <p>Type below, or press Mic and speak.</p>
              <div className="chips">{suggestions.map(s => <button key={s} onClick={() => send(s)}>{s}</button>)}</div>
            </div>
          )}
          {waiting ? <div className="msg agent thinking">{chat.status}</div> : null}
        </div>
      </div>
      </div>
      <div className="composer-wrap">
        <RunControls run={run} />
        {receipt && <small role="status">{receipt}</small>}
        {sendError && <div role="alert">{sendError}</div>}
        {topicError && <div role="alert">{topicError}</div>}
        {stopNotice ? <div role="status">{stopNotice}</div> : null}
        {clip ? <ClipboardPreview onUse={t => { setDraft(d => d + t); setClip(false); }} onClose={() => setClip(false)} /> : null}
        {pendingPics.length ? <div className="pics pending">
          {pendingPics.map((p, i) => (
            <span key={i} className="pending-pic">
              <img src={p} alt={`attachment ${i + 1}`} />
              <button className="ghost" title="Remove" onClick={() => onDropPic?.(i)}>×</button>
            </span>
          ))}
        </div> : null}
        <div className={`composer ${drop ? 'drop' : ''}`}
          onDragOver={e => { e.preventDefault(); setDrop(true); }} onDragLeave={() => setDrop(false)}
          onDrop={e => { e.preventDefault(); setDrop(false); add(e.dataTransfer.files); }}>
          <textarea ref={box} rows={1} value={draft} aria-label={`Message ${name}`} placeholder={hint || `Message ${name}…`}
            onChange={e => setDraft(e.target.value)}
            onPaste={e => {
              const files = Array.from(e.clipboardData?.files ?? []).filter(f => f.type.startsWith('image/'));
              if (files.length) { e.preventDefault(); files.forEach(f => onFile(f)); }
            }}
            onKeyDown={e => {
              if (e.key === 'Tab' && !e.shiftKey && hint) { e.preventDefault(); accept(); return; }
              if (e.key === 'Escape' && compact) window.close();
              if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing &&
                  (localStorage.getItem('jaeger.webui.sendShortcut') !== '⌘ / Ctrl + Enter' || e.ctrlKey || e.metaKey || e.altKey)) { e.preventDefault(); void send(draft, working && e.altKey && !pendingPics.length); }
            }} />
          {hint && <button className="use-hint" onClick={accept}>Use suggestion</button>}
          <div className="composer-row">
            <input ref={pick} type="file" hidden multiple onChange={e => { add(e.target.files); e.target.value = ''; }} />
            <ComposerControls attach={() => pick.current?.click()} clipboard={() => setClip(c => !c)} modelChanged={setModel} />
            {working && draft.trim() && <div className="followup-actions">
              <button onClick={() => send()}>Queue</button>
              {!pendingPics.length && <button onClick={() => send(draft, true)}>Steer</button>}</div>}
            {mic ? <button className="send voice recording" aria-label="Finish recording and send" onClick={onMic}>■</button>
              : working ? <button className="send stop" aria-label="Stop response" onClick={onStop}>■</button>
              : draft.trim() ? <button className="send" aria-label="Send message" disabled={topicPending} onClick={() => send()}>↑</button>
              : <button className="send voice" aria-label="Record voice message" title="Record voice message" disabled={topicPending} onClick={onMic}>
                  <span aria-hidden="true" dangerouslySetInnerHTML={{__html: ICONS.waveform}}/>
                </button>}
          </div>
        </div>
      </div>
    </div>
  );
}
