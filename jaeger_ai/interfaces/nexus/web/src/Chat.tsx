// The chat, copied from Omni's screen (replies on the left, the person's in a soft block on the right,
// tool calls folded under a reply, one composer at the bottom) and fitted to the Gateway, which takes text only.
// Swift counterparts here: files.pick (＋), clipboard.read with ClipboardPreview, mic.start/stop, tts.speak (Read aloud).
import { Fragment, useEffect, useLayoutEffect, useRef, useState, type ReactNode } from 'react';
import { Bookmark, Check, CheckCircle2, Copy, Download, ExternalLink, Loader2, Pencil, Plus, Square, Volume2, X, XCircle } from 'lucide-react';
import type { Chat as ChatState, MediaItem, Message, Tool } from './chat.ts';
import { useMemo } from 'react';
import { TopicRail } from './TopicRail.tsx';
import { resolveCheckpoints, type Topic } from './topics.ts';
import { ComposerControls } from './ComposerControls.tsx';
import { ComposerInputs } from './ComposerInputs';
import type { Capability } from './composerCapabilities';
import { RunControls, useRunState } from "./RunControls";
import { steer, act, composerRequest, spellcheck, learnWord, getCheckpoints, syncCheckpoints, pinCheckpoint, type Clip, type SmartCheckpoint, type SpellIssue, type SpellSegment } from './agent.ts';
import { FileChanges } from './FileChanges.tsx';
import { ICONS } from './app-shell/icons.js';
import { ReplyMarkdown } from './ReplyMarkdown.tsx';

type Props = {
  clearReference?: (value:null) => void; reference?: {url:string;request:number} | null; name: string; chat: ChatState; session?: string; suggestions: string[]; mic: boolean; compact?: boolean;
  historyReady?: boolean; onLoadOlder?: () => Promise<boolean>; loadingOlder?: boolean; livePanel?: ReactNode;
  topic?: {key: number; start: number} | null; topicPending?: boolean; topicError?: string;
  chatJump?: {messageId: number; request: number} | null; onChatJumpHandled?: (value: null) => void;
  coachingDraft?: string | null; clearCoachingDraft?: (value: null) => void;
  run: ReturnType<typeof useRunState>; stopNotice?: string; pendingPics?: string[]; onDropPic?: (i: number) => void;
  onSend: (text: string, pics?: string[]) => Promise<unknown>; onStop: () => void; onMic: () => void; onFile: (f: File) => void;
  onReadAloud?: (text: string) => Promise<void>; onStopRead?: () => void;
};

function formatElapsed(sec: number): string {
  const m = Math.floor(sec / 60);
  const s = sec % 60;
  return `${m}:${String(s).padStart(2, '0')}`;
}

function formatDuration(ms?: number): string {
  if (typeof ms !== 'number' || Number.isNaN(ms)) return '';
  if (ms < 1000) return `${Math.round(ms)}ms`;
  return `${(ms / 1000).toFixed(1)}s`;
}

function parseDetailObj(detail?: string): Record<string, unknown> | null {
  if (!detail) return null;
  const trimmed = detail.trim();
  if (!trimmed.startsWith('{')) return null;
  try {
    const parsed = JSON.parse(trimmed);
    return parsed && typeof parsed === 'object' ? (parsed as Record<string, unknown>) : null;
  } catch {
    return null;
  }
}

function shortPath(raw: unknown): string {
  const str = String(raw ?? '').trim();
  if (!str) return '';
  const parts = str.split('/').filter(Boolean);
  return parts.length > 2 ? `…/${parts.slice(-2).join('/')}` : str;
}

function describeTool(t: Tool): { label: string; target: string } {
  if (t.thinking) {
    const clean = (t.detail ?? '').replace(/\s+/g, ' ').trim();
    if (t.note) {
      const snippet = clean.length > 180 ? `${clean.slice(0, 178)}…` : clean;
      return { label: 'Update', target: snippet };
    }
    const tail = clean.length > 140 ? `…${clean.slice(-138)}` : clean;
    return { label: 'Reasoning', target: tail };
  }
  const args = parseDetailObj(t.detail);
  const name = (t.name || 'tool').toLowerCase();
  const pick = (...keys: string[]) => {
    for (const k of keys) {
      const v = args?.[k];
      if (typeof v === 'string' && v.trim()) return v.trim();
    }
    return '';
  };
  if (name === 'shell') {
    const cmd = pick('command', 'cmd').replace(/\s+/g, ' ');
    return { label: 'Running command', target: cmd.length > 72 ? `${cmd.slice(0, 70)}…` : cmd };
  }
  if (name === 'read_file') return { label: 'Reading file', target: shortPath(pick('path', 'file_path')) };
  if (name === 'edit_file') return { label: 'Editing file', target: shortPath(pick('path', 'file_path')) };
  if (name === 'write_file') return { label: 'Writing file', target: shortPath(pick('path', 'file_path')) };
  if (name === 'execute_code') return { label: 'Running Python check', target: '' };
  if (name === 'memory_recall' || name === 'memory_list') return { label: 'Checking memory', target: pick('query', 'topic', 'key') };
  if (name === 'memory_remember') return { label: 'Saving to memory', target: pick('key', 'topic') };
  if (name === 'apple_reminders') return { label: 'Checking Apple Reminders', target: pick('action', 'list_name', 'query') };
  if (name === 'apple_notes') return { label: 'Checking Apple Notes', target: pick('action', 'folder', 'query', 'title') };
  if (name === 'apple_calendar') return { label: 'Checking Calendar', target: pick('action', 'calendar', 'query') };
  if (name === 'list_mailboxes' || name === 'batch_move_mail' || name.includes('mail')) {
    return { label: name === 'batch_move_mail' ? 'Organizing Mail' : 'Checking Apple Mail', target: pick('account', 'mailbox', 'destination') };
  }
  if (name === 'web_search') return { label: 'Searching web', target: pick('query', 'q') };
  if (name === 'web_fetch') return { label: 'Reading webpage', target: pick('url') };
  if (name === 'open_in_browser') return { label: 'Opening browser', target: pick('url') };
  if (name === 'glob' || name === 'grep' || name === 'search_workspace') {
    return { label: 'Searching workspace', target: pick('pattern', 'query', 'path') };
  }
  if (name === 'index_workspace') return { label: 'Indexing files', target: shortPath(pick('path', 'root')) };
  if (name === 'tool_search' || name === 'tool_describe') return { label: 'Finding tool', target: pick('query', 'name', 'tool') };
  if (name === 'session_search') return { label: 'Searching past chats', target: pick('query') };
  if (name.startsWith('droid_')) return { label: 'Checking Droid', target: name.replace('droid_', '').replaceAll('_', ' ') };
  const pretty = name.replaceAll('_', ' ').replace(/^\w/, ch => ch.toUpperCase());
  const hint = pick('query', 'path', 'url', 'action', 'name', 'title', 'command');
  return { label: pretty, target: hint.length > 72 ? `${hint.slice(0, 70)}…` : hint };
}

function useElapsed(active: boolean): number {
  const [sec, setSec] = useState(0);
  useEffect(() => {
    if (!active) { setSec(0); return; }
    const start = Date.now();
    setSec(0);
    const id = window.setInterval(() => setSec(Math.floor((Date.now() - start) / 1000)), 1000);
    return () => window.clearInterval(id);
  }, [active]);
  return sec;
}

function LiveProgress({ m, status }: { m?: Message; status: string }) {
  const active = Boolean(m ? m.open : true);
  const elapsed = useElapsed(active);
  const tools = m?.tools ?? [];
  const running = [...tools].reverse().find(t => !t.thinking && t.phase === 'running');
  const latestThinking = [...tools].reverse().find(t => t.thinking && t.detail?.trim());
  const actionSteps = tools.filter(t => !t.thinking);
  const completedCount = actionSteps.filter(t => t.phase === 'completed').length;

  let headline = status || 'Working';
  if (running) {
    const desc = describeTool(running);
    headline = desc.target ? `${desc.label} · ${desc.target}` : `${desc.label}…`;
  } else if (m?.text && m.open) {
    headline = 'Drafting reply…';
  } else if (latestThinking && !actionSteps.length) {
    headline = 'Thinking…';
  } else if (status === 'Thinking' || status === 'Ready') {
    headline = actionSteps.length ? 'Synthesizing answer…' : 'Thinking…';
  }

  const recentSteps = actionSteps.slice(-5);
  const hiddenCount = Math.max(0, actionSteps.length - recentSteps.length);
  const thoughtSnippet = latestThinking ? describeTool(latestThinking).target : '';

  return (
    <div className="live-work-card" role="status" aria-live="polite">
      <div className="live-work-head">
        <span className="live-work-lead">
          <Loader2 size={14} className="spin live-work-spin" aria-hidden="true" />
          <strong className="live-work-title">{headline}</strong>
        </span>
        <span className="live-work-meta">
          {actionSteps.length > 0 ? (
            <span className="live-work-pill">
              {completedCount}/{actionSteps.length} {actionSteps.length === 1 ? 'step' : 'steps'}
            </span>
          ) : null}
          <span className="live-work-timer">{formatElapsed(elapsed)}</span>
        </span>
      </div>
      {recentSteps.length > 0 ? (
        <ul className="live-work-steps">
          {hiddenCount > 0 ? <li className="live-work-more">+{hiddenCount} earlier {hiddenCount === 1 ? 'step' : 'steps'}</li> : null}
          {recentSteps.map((t, idx) => {
            const desc = describeTool(t);
            const dur = formatDuration(t.durationMs);
            return (
              <li key={t.callId || idx} data-phase={t.phase || 'running'}>
                <span className="live-step-icon" aria-hidden="true">
                  {t.phase === 'completed' ? <CheckCircle2 size={13} />
                    : t.phase === 'failed' ? <XCircle size={13} />
                    : <Loader2 size={13} className="spin" />}
                </span>
                <span className="live-step-label">{desc.label}</span>
                {desc.target ? <code className="live-step-target">{desc.target}</code> : null}
                {dur ? <small className="live-step-dur">{dur}</small> : null}
              </li>
            );
          })}
        </ul>
      ) : null}
      {thoughtSnippet && !m?.text ? (
        <div className="live-work-thought">{thoughtSnippet}</div>
      ) : null}
    </div>
  );
}

function Tools({ m, status }: { m: Message; status?: string }) {
  if (m.open) {
    return <LiveProgress m={m} status={status || 'Working'} />;
  }
  if (!m.tools.length) return null;
  const labels = { running: 'Running', completed: 'Completed', failed: 'Failed', unconfirmed: 'Outcome unknown' };
  return (
    <details className="tools">
      <summary className="activity-heading">Activity · {m.tools.length} {m.tools.length === 1 ? 'step' : 'steps'}</summary>
      <ul>{m.tools.map((t, i) => {
        if (t.thinking) return <li key={i}><details className="reason-step">
          <summary>{t.note ? 'Step note' : 'Reasoning'}</summary><pre>{t.detail}</pre>
        </details></li>;
        const icon = /file|directory/.test(t.name) ? 'folder' : /browser|search/.test(t.name) ? 'link' : 'tools';
        const desc = describeTool(t);
        const row = <>
          <span className="step-icon" aria-hidden="true" dangerouslySetInnerHTML={{ __html: ICONS[icon] }} />
          <strong>{desc.label}</strong>
          {desc.target ? <code className="step-target-inline">{desc.target}</code> : null}
          <small data-phase={t.phase}>{t.phase && labels[t.phase]}{typeof t.durationMs === 'number' && ` · ${formatDuration(t.durationMs)}`}</small>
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

/** Reliable cross-environment copy (works in macOS WKWebView, desktop browsers, and Tailscale iOS/Safari). */
async function copyText(text: string): Promise<boolean> {
  const clean = text ?? '';
  let ok = false;
  if (typeof navigator !== 'undefined' && navigator.clipboard?.writeText) {
    try {
      await navigator.clipboard.writeText(clean);
      ok = true;
    } catch {
      /* fall back to shell action / execCommand */
    }
  }
  try {
    await act('clipboard.write', clean);
    ok = true;
  } catch {
    /* ignore if outside local shell */
  }
  if (!ok && typeof document !== 'undefined') {
    try {
      const ta = document.createElement('textarea');
      ta.value = clean;
      ta.style.cssText = 'position:fixed;left:-9999px;top:0;opacity:0';
      document.body.appendChild(ta);
      ta.focus();
      ta.select();
      ok = document.execCommand('copy');
      ta.remove();
    } catch {
      /* ignore */
    }
  }
  return ok;
}

function UserMessage({ m, index, pinned, onEdit, onPin }: { m: Message; index: number; pinned?: boolean; onEdit: (text: string) => void; onPin?: (m: Message) => void }) {
  const [copied, setCopied] = useState(false);
  const copy = () => {
    void copyText(m.text).then(ok => {
      if (ok) {
        setCopied(true);
        setTimeout(() => setCopied(false), 1200);
      }
    });
  };
  return (
    <div data-log-index={index} data-turn={index} data-msg-id={m.id} className="msg user">
      {m.pics?.length ? <div className="pics">{m.pics.map((p, k) => <img key={k} src={p} alt="attached" />)}</div> : null}
      <div className="text">{m.text}</div>
      {m.text ? (
        <div className="user-actions">
          <button type="button" className="copy" title="Copy message" onClick={copy}>
            {copied ? <Check size={13} aria-hidden="true" /> : <Copy size={13} aria-hidden="true" />}
            <span>{copied ? 'Copied' : 'Copy'}</span>
          </button>
          <button type="button" className="copy" title="Edit and resend in composer" onClick={() => onEdit(m.text)}>
            <Pencil size={13} aria-hidden="true" />
            <span>Edit</span>
          </button>
          {onPin && typeof m.id === 'number' ? (
            <button type="button" className={`copy${pinned ? ' active' : ''}`} title={pinned ? 'Kept on checkpoint rail (click to unpin)' : 'Keep as checkpoint on side rail'} onClick={() => onPin(m)}>
              <Bookmark size={13} aria-hidden="true" />
              <span>{pinned ? 'Kept' : 'Keep'}</span>
            </button>
          ) : null}
        </div>
      ) : null}
    </div>
  );
}

function formatMediaSize(bytes?: number): string {
  if (typeof bytes !== 'number' || !Number.isFinite(bytes) || bytes <= 0) return '';
  if (bytes >= 1024 * 1024) return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
  if (bytes >= 1024) return `${Math.round(bytes / 1024)} KB`;
  return `${bytes} B`;
}

function ReplyMedia({ items }: { items?: MediaItem[] }) {
  if (!items?.length) return null;
  return (
    <div className="reply-media">
      {items.map((item, idx) => {
        const label = item.caption || item.title || item.name || item.kind;
        const sizeLabel = formatMediaSize(item.sizeBytes);
        const dlHref = `${item.url}${item.url.includes('?') ? '&' : '?'}download=1`;
        return (
          <figure key={`${item.url}-${idx}`} className={`reply-media-card reply-media-${item.kind}`}>
            {item.kind === 'video' ? (
              <video controls playsInline preload="metadata" src={item.url}>
                Your browser does not support inline video playback.
              </video>
            ) : item.kind === 'audio' ? (
              <audio controls preload="metadata" src={item.url} />
            ) : (
              <a className="reply-media-img-link" href={item.url} target="_blank" rel="noreferrer" title="Open full image">
                <img src={item.url} alt={label} loading="lazy" />
              </a>
            )}
            <figcaption className="reply-media-foot">
              <span className="reply-media-caption" title={label}>
                {label}
                {sizeLabel ? <small className="reply-media-size"> · {sizeLabel}</small> : null}
              </span>
              <span className="reply-media-actions">
                <a className="reply-media-btn" href={item.url} target="_blank" rel="noreferrer" title="Open in new tab">
                  <ExternalLink size={13} aria-hidden="true" />
                  <span>Open</span>
                </a>
                <a className="reply-media-btn" href={dlHref} download={item.name || true} title="Download">
                  <Download size={13} aria-hidden="true" />
                  <span>Save</span>
                </a>
              </span>
            </figcaption>
          </figure>
        );
      })}
    </div>
  );
}

function Reply({ m, index, status, onReadAloud, onStopRead }: { m: Message; index: number; status?: string; onReadAloud?: (text: string) => Promise<void>; onStopRead?: () => void }) {
  const [copied, setCopied] = useState(false);
  const [readState, setReadState] = useState<'idle' | 'loading' | 'playing'>('idle');
  const [readErr, setReadErr] = useState('');
  const copy = () => {
    void copyText(shown(m.text)).then(ok => {
      if (ok) {
        setCopied(true);
        setTimeout(() => setCopied(false), 1200);
      }
    });
  };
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
    <div className="msg agent" data-log-index={index} data-msg-id={m.id}>
      <Tools m={m} status={status} />
      {m.text || m.visuals?.length ? <div className="reply-content">
        <ReplyMarkdown text={shown(m.text)} streaming={m.open} visuals={m.visuals} />
        {m.open ? <span className="caret" aria-hidden="true" /> : null}
      </div> : null}
      <ReplyMedia items={m.media} />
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

function HighlightedWord({ segments }: { segments: SpellSegment[] }) {
  return (
    <span className="spell-word">
      {segments.map((seg, idx) =>
        seg.kind === 'same'
          ? <Fragment key={idx}>{seg.text}</Fragment>
          : <mark key={idx} className={`spell-hl-${seg.kind}`}>{seg.text}</mark>
      )}
    </span>
  );
}

export function Chat({ reference, clearReference, name, chat, session, suggestions, mic, compact, historyReady = true, onLoadOlder, loadingOlder = false, livePanel, run, topic, topicPending, topicError, chatJump, onChatJumpHandled, coachingDraft, clearCoachingDraft, stopNotice, pendingPics = [], onDropPic, onSend, onStop, onMic, onFile, onReadAloud, onStopRead }: Props) {
  const [draft, setDraft] = useState(''), [clip, setClip] = useState(false), [drop, setDrop] = useState(false);
  const pickPhoto = useRef<HTMLInputElement>(null), pick = useRef<HTMLInputElement>(null), list = useRef<HTMLDivElement>(null), box = useRef<HTMLTextAreaElement>(null);
  const [spellCoachOn, setSpellCoachOn] = useState(() => {
    try { return localStorage.getItem('jaeger.webui.spellcoach') !== 'off'; } catch { return true; }
  });
  const [spellIssues, setSpellIssues] = useState<SpellIssue[]>([]);
  const [ignoredWords, setIgnoredWords] = useState<string[]>([]);
  const [coachNote, setCoachNote] = useState('');
  const coachNoteTimer = useRef<number | null>(null);
  const spellReqSeq = useRef(0);

  const flashCoachNote = (msg: string) => {
    setCoachNote(msg);
    if (coachNoteTimer.current) window.clearTimeout(coachNoteTimer.current);
    coachNoteTimer.current = window.setTimeout(() => setCoachNote(''), 4800);
  };

  const toggleSpellCoach = () => {
    setSpellCoachOn(prev => {
      const next = !prev;
      try { localStorage.setItem('jaeger.webui.spellcoach', next ? 'on' : 'off'); } catch { /* ignore */ }
      if (!next) setSpellIssues([]);
      return next;
    });
  };

  useEffect(() => () => {
    if (coachNoteTimer.current) window.clearTimeout(coachNoteTimer.current);
  }, []);

  useEffect(() => {
    if (!spellCoachOn || !draft.trim()) {
      setSpellIssues([]);
      return;
    }
    const seq = ++spellReqSeq.current;
    const timer = window.setTimeout(() => {
      spellcheck(draft).then(res => {
        if (seq !== spellReqSeq.current) return;
        const ignored = new Set(ignoredWords);
        const filtered = (res.issues || []).filter(it => !ignored.has(it.word.toLowerCase()));
        setSpellIssues(filtered);
      }).catch(() => {
        if (seq === spellReqSeq.current) setSpellIssues([]);
      });
    }, 340);
    return () => window.clearTimeout(timer);
  }, [draft, spellCoachOn, ignoredWords]);

  const applySpellFix = (issue: SpellIssue, replacement: string, tip?: string) => {
    setDraft(current => {
      if (current.slice(issue.start, issue.end) === issue.word) {
        return current.slice(0, issue.start) + replacement + current.slice(issue.end);
      }
      const idx = current.indexOf(issue.word);
      if (idx >= 0) {
        return current.slice(0, idx) + replacement + current.slice(idx + issue.word.length);
      }
      return current;
    });
    setSpellIssues(prev => prev.filter(it => !(it.start === issue.start && it.word === issue.word)));
    flashCoachNote(`${issue.word} → ${replacement}${tip ? ` (${tip})` : ''}`);
    box.current?.focus();
  };

  const applyAllSpellFixes = () => {
    const fixable = spellIssues.filter(it => it.suggestions.length > 0);
    if (!fixable.length) return;
    const sorted = [...fixable].sort((a, b) => b.start - a.start);
    setDraft(current => {
      let next = current;
      for (const issue of sorted) {
        const rep = issue.suggestions[0];
        if (next.slice(issue.start, issue.end) === issue.word) {
          next = next.slice(0, issue.start) + rep + next.slice(issue.end);
        }
      }
      return next;
    });
    const summary = fixable.slice(0, 3).map(it => `${it.word} → ${it.suggestions[0]}`).join(' · ');
    const extra = fixable.length > 3 ? ` +${fixable.length - 3} more` : '';
    setSpellIssues([]);
    flashCoachNote(`Fixed ${fixable.length}: ${summary}${extra}`);
    box.current?.focus();
  };

  const handleLearnWord = (word: string) => {
    const low = word.toLowerCase();
    setIgnoredWords(prev => (prev.includes(low) ? prev : [...prev, low]));
    setSpellIssues(prev => prev.filter(it => it.word.toLowerCase() !== low));
    void learnWord(word).then(
      () => flashCoachNote(`Added "${word}" to your dictionary`),
      () => flashCoachNote(`Ignored "${word}" for this session`),
    );
    box.current?.focus();
  };

  const handleIgnoreWord = (word: string) => {
    const low = word.toLowerCase();
    setIgnoredWords(prev => (prev.includes(low) ? prev : [...prev, low]));
    setSpellIssues(prev => prev.filter(it => it.word.toLowerCase() !== low));
    box.current?.focus();
  };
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
  const restoreAnchor = useRef<{index:number; msgId?: number; top:number} | null>(null);
  const jumpPending = useRef<number | null>(null);
  const pendingMsgJump = useRef<number | null>(null);
  const [smartCheckpoints, setSmartCheckpoints] = useState<SmartCheckpoint[]>([]);
  const [activeProject, setActiveProject] = useState('');
  const [syncingCheckpoints, setSyncingCheckpoints] = useState(false);
  const lastSyncedCount = useRef(0);

  useEffect(() => {
    if (!session || compact) return;
    let alive = true;
    getCheckpoints(session).then(res => {
      if (!alive || !res?.ok) return;
      setSmartCheckpoints(res.checkpoints || []);
      setActiveProject(res.active_project || '');
    }).catch(() => {});
    return () => { alive = false; };
  }, [session, compact]);

  // Dynamically refresh AI checkpoints shortly after new turns finish
  useEffect(() => {
    if (!session || compact || chat.busy || !historyReady) return;
    const count = chat.messages.length;
    if (count < 2 || count === lastSyncedCount.current) return;
    if (lastSyncedCount.current === 0) {
      lastSyncedCount.current = count;
      return;
    }
    const timer = window.setTimeout(() => {
      lastSyncedCount.current = count;
      setSyncingCheckpoints(true);
      syncCheckpoints(session, true).then(res => {
        if (res?.ok) {
          setSmartCheckpoints(res.checkpoints || []);
          setActiveProject(res.active_project || '');
        }
      }).catch(() => {}).finally(() => setSyncingCheckpoints(false));
    }, 2400);
    return () => window.clearTimeout(timer);
  }, [session, compact, chat.busy, chat.messages.length, historyReady]);

  const refreshSmartCheckpoints = () => {
    if (!session || syncingCheckpoints) return;
    setSyncingCheckpoints(true);
    syncCheckpoints(session, true).then(res => {
      if (res?.ok) {
        setSmartCheckpoints(res.checkpoints || []);
        setActiveProject(res.active_project || '');
      }
    }).catch(() => {}).finally(() => setSyncingCheckpoints(false));
  };

  const toggleCheckpointPin = (cp: { messageId?: number; title?: string; project?: string; summary?: string }) => {
    if (!session || !cp.messageId) return;
    pinCheckpoint(session, {
      message_id: cp.messageId,
      title: cp.title,
      project: cp.project || activeProject,
      summary: cp.summary,
    }).then(res => {
      if (res?.ok) {
        setSmartCheckpoints(res.checkpoints || []);
        if (res.active_project) setActiveProject(res.active_project);
      }
    }).catch(() => {});
  };

  const triggerLoadOlder = () => {
    if (!onLoadOlder || loadingOlder || !chat.hasOlder) return;
    const viewport = list.current;
    if (viewport && !restoreAnchor.current) {
      const first = viewport.querySelector<HTMLElement>('[data-log-index]');
      if (first) {
        const rawId = first.dataset.msgId ? Number(first.dataset.msgId) : undefined;
        restoreAnchor.current = {
          index: Number(first.dataset.logIndex || start),
          msgId: Number.isFinite(rawId) ? rawId : undefined,
          top: first.getBoundingClientRect().top,
        };
      }
    }
    follow.current = false;
    setOlderCount(n => n + 60);
    void onLoadOlder();
  };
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
    const anchor = pending !== null
      ? viewport.querySelector<HTMLElement>(`[data-log-index="${pending}"]`)
      : saved?.msgId
        ? viewport.querySelector<HTMLElement>(`[data-msg-id="${saved.msgId}"]`)
        : viewport.querySelector<HTMLElement>(`[data-log-index="${saved?.index}"]`);
    if (anchor) viewport.scrollTop += anchor.getBoundingClientRect().top - (pending === null ? saved!.top : viewport.getBoundingClientRect().top + 12);
    restoreAnchor.current = null;
    jumpPending.current = null;
  }, [start, chat.messages.length]);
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
  const [composerInput, setComposerInput] = useState<'library' | 'sketch' | null>(null);
  const [capability, setCapability] = useState<Capability | null>(null);
  const add = (files: FileList | File[] | null) => Array.from(files ?? []).forEach(async f => {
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
    const trimmed = text.trim();
    if ((!trimmed && !pendingPics.length) || topicPending) return;
    follow.current = true;
    if (submitting.current) return;
    submitting.current = true;
    setSendError('');
    try {
      if (redirect && trimmed && !/^\/goal(?:\s|$)/i.test(trimmed)) {
        const result = await steer(trimmed);
        setSendError('');
        setReceipt(result.steered ? 'Direction sent to the current run' : 'Sent as a new turn');
      } else {
        const outgoing = capability?.instruction && !/^\//.test(trimmed)
          ? `${capability.instruction}\n\n${trimmed || 'Use the attached image as input.'}`
          : trimmed;
        const wasWorking = working;
        await onSend(outgoing);
        if (wasWorking) setReceipt('Added to queue — will run next');
        setCapability(current => current === capability ? null : current);
      }
      setDraft(current => current === text ? '' : current);
      run.refresh();
    } catch (error) { setSendError((error as Error).message); }
    finally { submitting.current = false; }
  };
  // Smart AI checkpoints mapped onto the loaded timeline (plus unloaded older milestones).
  const topics = useMemo(
    () => resolveCheckpoints(chat.messages, smartCheckpoints),
    [chat.messages.length, chat.messages[0], smartCheckpoints],
  );
  const pinnedMsgIds = useMemo(
    () => new Set(smartCheckpoints.filter(c => c.pinned).map(c => c.message_id)),
    [smartCheckpoints],
  );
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
  async function jumpToCheckpoint(cp: Topic) {
    if (cp.start >= 0) {
      jumpToTurn(cp.start);
      return;
    }
    if (!cp.messageId || !onLoadOlder) return;
    pendingMsgJump.current = cp.messageId;
    follow.current = false;
    // Page backwards cleanly until the target message is loaded into the timeline.
    for (let attempt = 0; attempt < 12; attempt++) {
      const loaded = await onLoadOlder();
      if (!loaded) break;
    }
  }
  useEffect(() => {
    const targetId = pendingMsgJump.current;
    if (!targetId) return;
    const idx = chat.messages.findIndex(m => m.id === targetId);
    if (idx < 0) return;
    pendingMsgJump.current = null;
    jumpToTurn(idx);
  }, [chat.messages]);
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
      {livePanel}
      <div className="log-viewport">
      {!compact && (
        <TopicRail
          topics={topics}
          activeProject={activeProject}
          syncing={syncingCheckpoints}
          list={list}
          jump={cp => void jumpToCheckpoint(cp)}
          onTogglePin={toggleCheckpointPin}
          onRefresh={session ? refreshSmartCheckpoints : undefined}
        />
      )}
      <div className="messages" ref={list} onWheel={event => {
        if (earlierHidden && start === topicStart && event.deltaY < 0 && event.currentTarget.scrollTop <= 1) revealEarlier();
        else if (!compact && start === 0 && chat.hasOlder && !loadingOlder && event.deltaY < 0 && event.currentTarget.scrollTop <= 1) triggerLoadOlder();
      }} onScroll={({ currentTarget: el }) => {
        follow.current = el.scrollHeight - el.clientHeight - el.scrollTop <= 48;
        if (!compact && el.scrollTop <= 36 && !restoreAnchor.current && jumpPending.current === null) {
          if (start > (earlierHidden ? topicStart : 0)) {
            const first = el.querySelector<HTMLElement>('[data-log-index]');
            if (first) {
              const rawId = first.dataset.msgId ? Number(first.dataset.msgId) : undefined;
              restoreAnchor.current = { index: start, msgId: Number.isFinite(rawId) ? rawId : undefined, top: first.getBoundingClientRect().top };
              setOlderCount(n => n + 60);
            }
          } else if (start === 0 && chat.hasOlder && onLoadOlder && !loadingOlder) {
            triggerLoadOlder();
          }
        }
      }}>
        <div className="column">
          {!compact && !earlierHidden && chat.hasOlder ? (
            <button type="button" className="ghost show-earlier" disabled={loadingOlder} onClick={triggerLoadOlder}>
              {loadingOlder ? 'Loading earlier messages…' : '↑ Load earlier messages'}
            </button>
          ) : null}
          {earlierHidden && <button type="button" className="ghost show-earlier" onClick={revealEarlier}>↑ Show earlier messages</button>}
          {shown.map((m, i) => <Fragment key={m.id ?? `live-${start + i}`}>
            {topic && !earlierHidden && start+i === topicStart && topicStart > 0 &&
              <div className="topic-divider">New topic</div>}
            {m.role === 'user' ? (
              <UserMessage
                index={start + i}
                m={m}
                pinned={typeof m.id === 'number' && pinnedMsgIds.has(m.id)}
                onPin={session ? msg => toggleCheckpointPin({
                  messageId: msg.id,
                  title: msg.text.trim().replace(/\s+/g, ' ').slice(0, 64),
                  project: activeProject || 'Pinned',
                  summary: msg.text.trim().replace(/\s+/g, ' ').slice(0, 140),
                }) : undefined}
                onEdit={text => {
                  setDraft(text);
                  requestAnimationFrame(() => {
                    const el = box.current;
                    if (el) {
                      el.focus();
                      el.setSelectionRange(text.length, text.length);
                    }
                  });
                }}
              />
            )
            : m.role === 'note' ? <div data-log-index={start+i} className="msg note">{m.text}</div>
            : <Reply index={start+i} m={m} status={chat.status} onReadAloud={onReadAloud} onStopRead={onStopRead} />}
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
          {waiting ? <div className="msg agent"><LiveProgress status={chat.status} /></div> : null}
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
        {spellCoachOn && (spellIssues.length > 0 || coachNote) ? (
          <div className="spell-coach" role="region" aria-label="Spelling Coach">
            {spellIssues.length > 0 ? (
              <>
                <div className="spell-coach-head">
                  <span className="spell-coach-title">
                    <strong>Spelling Coach</strong>
                    <span className="spell-coach-count">{spellIssues.length} {spellIssues.length === 1 ? 'tip' : 'tips'}</span>
                  </span>
                  {spellIssues.some(it => it.suggestions.length > 0) ? (
                    <button type="button" className="spell-fix-all" onClick={applyAllSpellFixes}>
                      Fix all
                    </button>
                  ) : null}
                </div>
                <div className="spell-coach-list">
                  {spellIssues.map((issue, idx) => {
                    const opts = issue.options?.length
                      ? issue.options
                      : issue.suggestions.map(s => ({ word: s, tip: issue.tip, segments: issue.segments }));
                    const primary = opts[0];
                    const alts = opts.slice(1, 3);
                    return (
                      <div key={`${issue.start}-${issue.word}-${idx}`} className="spell-pill">
                        {primary ? (
                          <button
                            type="button"
                            className="spell-pill-main"
                            title={`Click to replace "${issue.word}" with "${primary.word}" (${primary.tip})`}
                            onClick={() => applySpellFix(issue, primary.word, primary.tip)}
                          >
                            <del className="spell-wrong">{issue.word}</del>
                            <span className="spell-arrow" aria-hidden="true">→</span>
                            <HighlightedWord segments={primary.segments} />
                            <span className="spell-tip">{primary.tip}</span>
                          </button>
                        ) : (
                          <span className="spell-pill-main static">
                            <span className="spell-wrong">{issue.word}</span>
                            <span className="spell-tip">{issue.tip}</span>
                          </span>
                        )}
                        {alts.map(alt => (
                          <button
                            key={alt.word}
                            type="button"
                            className="spell-alt"
                            title={`Use "${alt.word}" (${alt.tip})`}
                            onClick={() => applySpellFix(issue, alt.word, alt.tip)}
                          >
                            {alt.word}
                          </button>
                        ))}
                        <button
                          type="button"
                          className="spell-act"
                          title={`Add "${issue.word}" to macOS dictionary`}
                          aria-label={`Add ${issue.word} to dictionary`}
                          onClick={() => handleLearnWord(issue.word)}
                        >
                          <Plus size={12} aria-hidden="true" />
                        </button>
                        <button
                          type="button"
                          className="spell-act"
                          title={`Ignore "${issue.word}"`}
                          aria-label={`Ignore ${issue.word}`}
                          onClick={() => handleIgnoreWord(issue.word)}
                        >
                          <X size={12} aria-hidden="true" />
                        </button>
                      </div>
                    );
                  })}
                </div>
              </>
            ) : null}
            {coachNote ? (
              <div className="spell-coach-note" role="status" aria-live="polite">
                <Check size={12} aria-hidden="true" />
                <span>{coachNote}</span>
              </div>
            ) : null}
          </div>
        ) : null}
        <div className={`composer ${drop ? 'drop' : ''}`}
          onDragOver={e => { e.preventDefault(); setDrop(true); }} onDragLeave={() => setDrop(false)}
          onDrop={e => { e.preventDefault(); setDrop(false); add(e.dataTransfer.files); }}>
          <textarea ref={box} rows={1} value={draft} aria-label={`Message ${name}`} placeholder={hint || `Message ${name}…`}
            spellCheck={spellCoachOn} autoCorrect={spellCoachOn ? 'on' : 'off'} autoCapitalize="sentences"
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
          {capability && <button type="button" className="compose-capability-badge" aria-label={'Remove ' + capability.label} onClick={() => setCapability(null)}>{capability.label} ×</button>}
          {composerInput && <ComposerInputs kind={composerInput} onClose={() => setComposerInput(null)} onAttach={file => add([file])} />}
          <div className="composer-row">
            <input ref={pickPhoto} className="sr-file" type="file" accept="image/*" multiple onChange={e => { add(e.target.files); e.target.value = ''; }} />
            <input ref={pick} className="sr-file" type="file" multiple onChange={e => { add(e.target.files); e.target.value = ''; }} />
            <ComposerControls attachPhoto={() => pickPhoto.current?.click()} attach={() => pick.current?.click()} clipboard={() => setClip(c => !c)} modelChanged={setModel}
              input={setComposerInput} selectCapability={next => { setCapability(next); box.current?.focus(); }} />
            <button
              type="button"
              className={`spell-toggle${spellCoachOn ? ' on' : ''}`}
              aria-pressed={spellCoachOn}
              aria-label={spellCoachOn ? 'Spelling Coach on' : 'Spelling Coach off'}
              title={spellCoachOn ? 'Spelling Coach ON — shows letter-by-letter spelling tips (click to pause)' : 'Spelling Coach OFF — click to enable'}
              onClick={toggleSpellCoach}
            >
              ABC
            </button>
            {working && (draft.trim() || pendingPics.length > 0) && <div className="followup-actions">
              <button type="button" onClick={() => void send()}>Queue</button>
              {draft.trim() && !pendingPics.length && <button type="button" onClick={() => void send(draft, true)}>Steer</button>}</div>}
            {mic ? <button className="send voice recording" aria-label="Finish recording and send" onClick={onMic}>■</button>
              : working ? <button className="send stop" aria-label="Stop response" onClick={onStop}>■</button>
              : (draft.trim() || pendingPics.length > 0) ? <button className="send" aria-label="Send message" disabled={topicPending} onClick={() => send()}>↑</button>
              : <button className="send voice" aria-label="Record voice message" title="Record voice message" disabled={topicPending} onClick={onMic}>
                  <span aria-hidden="true" dangerouslySetInnerHTML={{__html: ICONS.waveform}}/>
                </button>}
          </div>
        </div>
      </div>
    </div>
  );
}
