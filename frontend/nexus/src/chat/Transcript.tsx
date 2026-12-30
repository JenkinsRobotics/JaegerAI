// The transcript: history, the reply being streamed (reasoning collapsed, tool cards, markdown), failed rows with Retry,
// a thinking indicator while the first token is awaited, auto-follow near the bottom and a "Jump to latest" button.
import { memo, useLayoutEffect, useRef, useState, type UIEvent } from 'react';
import { Check, ChevronDown, ChevronRight, Copy, FileDiff, PanelRight, RotateCcw, RotateCw, Wrench } from 'lucide-react';
import { useTranscriptJump } from './useTranscriptJump.ts';
import { Markdown } from './Markdown.tsx';
import { RequestCard } from './RequestCard.tsx';
import { CoordinationCard } from './CoordinationCard.tsx';
import { parseCoordinationMetadata } from './coordination-model.ts';
import { summarize } from './format.ts';
import { extractToolFiles, formatToolArgs, formatToolDuration, hasDisplayArgs } from './tool-card-model.ts';
import type { RequestDecision, SessionDiffInfo, SubagentRun } from '../gateway/index.ts';
import { summarizeAlertPill } from './routine-filter.ts';
import { groupTranscriptRows } from './handoffs.ts';
import { GroupedHandoffPill, LiveWorkingPill, SingleHandoffPill } from './HandoffIndicators.tsx';
import { isWorkspaceFileTool, resolveTurnCheckpointBadge, type TurnCheckpointBadge } from './live-plan.ts';
import type { ChatRow, ChatState, MessageRow, OpenRequest, ReplyDraft, ReplyRow, ToolCall } from './state.ts';

const NEAR_BOTTOM = 2;
const MAX_SCROLL_MEMORY = 100;
const sessionScrollMemory = new Map<string, { scrollTop: number; pinned: boolean }>();

function saveScrollMemory(sessionId: string, entry: { scrollTop: number; pinned: boolean }) {
  if (sessionScrollMemory.has(sessionId)) {
    sessionScrollMemory.delete(sessionId);
  } else if (sessionScrollMemory.size >= MAX_SCROLL_MEMORY) {
    const oldest = sessionScrollMemory.keys().next().value;
    if (oldest !== undefined) sessionScrollMemory.delete(oldest);
  }
  sessionScrollMemory.set(sessionId, entry);
}

export function Transcript({
  agentName = 'Jaeger',
  state,
  onRetry,
  onRespond,
  onOpenActivity,
  activeSubagents = [],
  onStopSubagent,
  onOpenAgents,
  sessionDiff,
  onOpenReview,
  onOpenRewind,
  onPopOutCode,
  onOpenBotSession,
}: {
  agentName?: string;
  state: ChatState;
  onRetry: (rowId: string) => void;
  onRespond?: (requestId: string, decision: RequestDecision, value?: string, selectedIds?: string[]) => void;
  onOpenActivity?: () => void;
  activeSubagents?: readonly SubagentRun[];
  onStopSubagent?: (agentId: string) => void;
  onOpenAgents?: () => void;
  sessionDiff?: SessionDiffInfo | null;
  onOpenReview?: () => void;
  onOpenRewind?: (checkpointId?: string) => void;
  onPopOutCode?: (lang: string, code: string) => void;
  onOpenBotSession?: (botId: string, targetSessionId?: string) => void;
}) {
  const scroller = useRef<HTMLDivElement>(null);
  const [pinned, setPinned] = useState(true); // true while the view follows the newest content
  const stick = useRef(true);
  const programmaticTop = useRef<number | null>(null);
  const jumpRaf = useRef<number | null>(null);
  const anchor = useRef<{ id: string; offset: number } | null>(null);
  const content = useRef<HTMLDivElement>(null);
  const pendingRestoreSid = useRef<string | null>(null);
  // A temporary layout collapse can clamp scrollTop and then grow back before
  // ResizeObserver runs. A scroll event alone isn't evidence of reader intent.
  const readerUntil = useRef(0);
  const markReader = () => { readerUntil.current = performance.now() + 500; };
  const touchStartY = useRef<number | null>(null);

  const setScrollTopProgrammatic = (el: HTMLDivElement, top: number) => {
    const before = el.scrollTop;
    if (typeof el.scrollTo === 'function') {
      try {
        el.scrollTo({ top, behavior: 'instant' as ScrollBehavior });
      } catch {
        el.scrollTop = top;
      }
    } else {
      el.scrollTop = top;
    }
    const maxTop = Math.max(0, el.scrollHeight - el.clientHeight);
    const target = top >= maxTop ? maxTop : Math.max(0, top);
    if (Math.abs(el.scrollTop - target) > 1) {
      el.scrollTop = top;
    }
    // Ignore only the position we wrote, never a frame of reader input.
    if (el.scrollTop !== before) programmaticTop.current = el.scrollTop;
  };

  const captureAnchor = (el: HTMLDivElement) => {
    const top = el.getBoundingClientRect().top;
    anchor.current = null;
    const nodes = el.querySelectorAll<HTMLElement>('[data-message-id]');
    for (const node of nodes) {
      const rect = node.getBoundingClientRect();
      if (rect.bottom > top + 4) {
        const id = node.dataset.messageId;
        if (id) anchor.current = { id, offset: rect.top - top };
        return;
      }
    }
  };

  const isLatest = (el: HTMLDivElement) => el.scrollHeight - el.clientHeight - el.scrollTop < NEAR_BOTTOM;
  const follow = (el: HTMLDivElement) => {
    setScrollTopProgrammatic(el, el.scrollHeight);
    setPinned(isLatest(el));
  };

  // Save on scroll, not after React replaces the old history (already clamped by then).
  useLayoutEffect(() => {
    anchor.current = null;
    programmaticTop.current = null;
    touchStartY.current = null;
    readerUntil.current = 0;
    pendingRestoreSid.current = state.sessionId;
    stick.current = true;
    setPinned(true);
    return () => {
      if (jumpRaf.current !== null) cancelAnimationFrame(jumpRaf.current);
      jumpRaf.current = null;
    };
  }, [state.sessionId]);

  useLayoutEffect(() => {
    const el = scroller.current;
    const sid = state.sessionId;
    if (!el || !sid || pendingRestoreSid.current !== sid || !state.rows.length) return;
    pendingRestoreSid.current = null;
    const saved = sessionScrollMemory.get(sid);
    if (!saved || saved.pinned) return;
    setScrollTopProgrammatic(el, saved.scrollTop);
    stick.current = isLatest(el);
    setPinned(stick.current);
    if (!stick.current) captureAnchor(el);
  }, [state.sessionId, state.rows.length]);

  const onScroll = (e: UIEvent<HTMLDivElement>) => {
    const el = e.currentTarget;
    const expected = programmaticTop.current;
    programmaticTop.current = null;
    if (expected === el.scrollTop || (pendingRestoreSid.current && !state.pending)) return;
    pendingRestoreSid.current = null;
    const atBottom = isLatest(el);
    if (stick.current && !atBottom && performance.now() > readerUntil.current) {
      follow(el);
      return;
    }
    stick.current = atBottom;
    setPinned(atBottom);
    if (state.sessionId) {
      saveScrollMemory(state.sessionId, { scrollTop: el.scrollTop, pinned: atBottom });
    }
    if (atBottom) anchor.current = null;
    else captureAnchor(el);
  };

  // Explicit user upward scroll intent (wheel or touch drag) immediately unpins so streaming never fights the user.
  const onWheel = (e: React.WheelEvent<HTMLDivElement>) => {
    if (e.deltaY < 0) markReader();
    if (e.deltaY < -2 && stick.current && e.currentTarget.scrollHeight > e.currentTarget.clientHeight) {
      stick.current = false;
      setPinned(false);
      if (scroller.current) captureAnchor(scroller.current);
    }
  };
  const onTouchStart = (e: React.TouchEvent<HTMLDivElement>) => {
    touchStartY.current = e.touches[0]?.clientY ?? null;
  };
  const onTouchMove = (e: React.TouchEvent<HTMLDivElement>) => {
    markReader();
    const startY = touchStartY.current;
    const curY = e.touches[0]?.clientY;
    if (startY !== null && curY !== undefined && curY - startY > 6 && stick.current && e.currentTarget.scrollHeight > e.currentTarget.clientHeight) {
      stick.current = false;
      setPinned(false);
      if (scroller.current) captureAnchor(scroller.current);
    }
  };
  const onTouchEnd = () => {
    touchStartY.current = null;
  };

  useLayoutEffect(() => {
    const el = scroller.current;
    if (stick.current && el) follow(el);
  }, [state.sessionId, state.rows, state.pending]);

  // Observe the full stack: earlier cards and media resize independently of the last row.
  useLayoutEffect(() => {
    const el = scroller.current;
    const stack = content.current;
    if (!el || !stack) return;
    const reconcile = () => {
      if (!el.clientHeight) return;
      if (stick.current) return follow(el);
      const saved = anchor.current;
      const target = saved && el.querySelector<HTMLElement>(`[data-message-id="${CSS.escape(saved.id)}"]`);
      if (target && saved) {
        const delta = target.getBoundingClientRect().top - el.getBoundingClientRect().top - saved.offset;
        if (Math.abs(delta) > 1) setScrollTopProgrammatic(el, el.scrollTop + delta);
      }
      stick.current = isLatest(el);
      setPinned(stick.current);
      if (stick.current) anchor.current = null;
      else captureAnchor(el);
      if (state.sessionId) saveScrollMemory(state.sessionId, { scrollTop: el.scrollTop, pinned: stick.current });
    };
    const ro = typeof ResizeObserver === 'undefined' ? null : new ResizeObserver(reconcile);
    ro?.observe(el);
    ro?.observe(stack);
    el.addEventListener('load', reconcile, true);
    return () => {
      ro?.disconnect();
      el.removeEventListener('load', reconcile, true);
    };
  }, [state.sessionId]);

  const navigation = useTranscriptJump(scroller, state, pinned);
  const jump = () => {
    const el = scroller.current;
    if (!el) return;
    if (jumpRaf.current !== null && typeof cancelAnimationFrame === 'function') {
      cancelAnimationFrame(jumpRaf.current);
      jumpRaf.current = null;
    }
    // Intermediate smooth-scroll events look like the reader scrolling away; snap instantly and
    // confirm on the next animation frame after the jump pill unmounts / layout settles.
    pendingRestoreSid.current = null;
    readerUntil.current = 0;
    const top = navigation.readTop(el);
    if (top !== null && top < el.scrollHeight - el.clientHeight - NEAR_BOTTOM) {
      setScrollTopProgrammatic(el, top);
      stick.current = isLatest(el);
      setPinned(stick.current);
      if (!stick.current) captureAnchor(el);
      if (state.sessionId) saveScrollMemory(state.sessionId, { scrollTop: el.scrollTop, pinned: stick.current });
      return;
    }
    stick.current = true;
    anchor.current = null;
    const confirm = () => {
      jumpRaf.current = null;
      if (!stick.current) return;
      follow(el);
      if (state.sessionId && isLatest(el)) saveScrollMemory(state.sessionId, { scrollTop: el.scrollTop, pinned: true });
    };
    confirm();
    if (typeof requestAnimationFrame === 'function') jumpRaf.current = requestAnimationFrame(confirm);
  };

  const thinking = state.pending && !state.pending.answer && !state.pending.reasoning && state.pending.tools.length === 0;
  const segments = groupTranscriptRows(state.rows);
  let latestAssistantRowId: string | null = null;
  if (!state.pending) {
    for (let i = state.rows.length - 1; i >= 0; i--) {
      const r = state.rows[i];
      if (r.kind === 'reply' || (r.kind === 'message' && r.role === 'assistant' && r.classification !== 'alert')) {
        latestAssistantRowId = r.id;
        break;
      }
    }
  }

  return (
    <div className="nx-chat-transcript-wrap">
      <div className="nx-chat-transcript" ref={scroller} onScroll={onScroll} onWheel={onWheel}
        onPointerDown={e => { if (e.target === e.currentTarget) markReader(); }}
        onPointerMove={e => { if (e.buttons) markReader(); }}
        onKeyDown={e => { if (['ArrowUp', 'PageUp', 'Home', ' '].includes(e.key)) markReader(); }} onTouchStart={onTouchStart} onTouchMove={onTouchMove} onTouchEnd={onTouchEnd} role="log" aria-live="polite" aria-label="Conversation">
        <div ref={content} className="nx-transcript-content">
          {state.rows.length === 0 && !state.pending && activeSubagents.length === 0 ? <EmptyTranscript /> : null}
          {segments.map((seg) => {
            if (seg.kind === 'handoff-single') {
              return <SingleHandoffPill key={seg.id} entry={seg.entry} onOpenAgents={onOpenAgents} />;
            }
            if (seg.kind === 'handoff-group') {
              return <GroupedHandoffPill key={seg.id} id={seg.id} label={seg.label} entries={seg.entries} onOpenAgents={onOpenAgents} />;
            }
            const checkpoint = resolveTurnCheckpointBadge(
              seg.row,
              seg.row.id === latestAssistantRowId,
              sessionDiff,
            );
            return (
              <RowView
                agentName={agentName}
                key={seg.row.id}
                row={seg.row}
                onRetry={onRetry}
                onOpenActivity={onOpenActivity}
                checkpoint={checkpoint}
                onOpenReview={onOpenReview}
                onOpenRewind={onOpenRewind}
                onPopOutCode={onPopOutCode}
                onOpenBotSession={onOpenBotSession}
              />
            );
          })}
          {state.pending ? <ReplyView agentName={agentName} reply={draftToReply(state.pending)} streaming onRetry={onRetry} onOpenReview={onOpenReview} onPopOutCode={onPopOutCode} /> : null}
          {state.openRequest && onRespond ? <RequestCard request={state.openRequest} onRespond={onRespond} /> : null}
          {activeSubagents.length > 0 ? <LiveWorkingPill subagents={activeSubagents} onStop={onStopSubagent} onInspect={onOpenAgents} /> : null}
          {thinking ? <div className="nx-chat-thinking"><span className="nx-chat-dots"><i /><i /><i /></span>Thinking{state.turnState && state.turnState !== 'thinking' ? `: ${state.turnState}` : ''}…</div> : null}
        </div>
      </div>
      {!pinned ? (
        <button type="button" className="nx-chat-jump jg-glass-material" onClick={jump}>
          <ChevronDown size={15} /> {navigation.label}
        </button>
      ) : null}
    </div>
  );
}

function EmptyTranscript() {
  return <div className="nx-chat-empty">Say hello to start the conversation.</div>;
}

function draftToReply(draft: ReplyDraft): ReplyRow {
  return { kind: 'reply', id: `reply:${draft.requestId}`, requestId: draft.requestId, answer: draft.answer, reasoning: draft.reasoning, tools: draft.tools, status: 'complete' };
}

function formatTime(ms?: number): string {
  if (!ms) return '';
  try {
    return new Date(ms).toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' });
  } catch {
    return '';
  }
}

function CopyMeta({ text, createdAt }: { text: string; createdAt?: number }) {
  const [copied, setCopied] = useState(false);
  const time = formatTime(createdAt);
  const copy = () => {
    if (!text) return;
    navigator.clipboard?.writeText(text).then(() => {
      setCopied(true);
      setTimeout(() => setCopied(false), 1600);
    }).catch(() => {});
  };
  return (
    <div className="nx-chat-meta">
      {time ? <span className="nx-chat-meta-time">{time}</span> : null}
      {text ? (
        <button type="button" className="nx-chat-meta-copy" onClick={copy} aria-label="Copy message">
          {copied ? <><Check size={12} />Copied</> : <><Copy size={12} />Copy</>}
        </button>
      ) : null}
    </div>
  );
}

function AlertPillRow({ row, onOpenActivity }: { row: MessageRow; onOpenActivity?: () => void }) {
  const info = summarizeAlertPill(row.content, row.metadata);
  return (
    <div className="nx-chat-row nx-chat-row-system" data-message-id={row.id}>
      <details className="nx-chat-system-pill">
        <summary>
          <span className="nx-chat-pill-dot nx-chat-pill-dot-alert" aria-hidden="true" />
          <span className="nx-chat-pill-status">{info.status}</span>
          <span className="nx-chat-pill-title">{info.title}</span>
          {onOpenActivity ? (
            <button type="button" className="nx-chat-pill-link" onClick={(e) => { e.preventDefault(); onOpenActivity(); }}>
              View in Activity
            </button>
          ) : null}
        </summary>
        {info.preview ? <div className="nx-chat-system-pill-body">{info.preview}</div> : null}
      </details>
    </div>
  );
}

/* handoffs rendered via HandoffIndicators */

function CheckpointPill({
  badge,
  onOpenReview,
  onOpenRewind,
}: {
  badge: TurnCheckpointBadge;
  onOpenReview?: () => void;
  onOpenRewind?: (checkpointId?: string) => void;
}) {
  const shortId = badge.checkpointId ? badge.checkpointId.slice(0, 10) : null;
  const diffLabel =
    badge.changedFilesCount > 0
      ? `View diff (${badge.changedFilesCount} ${badge.changedFilesCount === 1 ? 'file' : 'files'})`
      : 'View diff';
  const revertLabel =
    badge.changedFilesCount > 0
      ? `Revert ${badge.changedFilesCount} ${badge.changedFilesCount === 1 ? 'file' : 'files'}`
      : 'Revert changes';
  return (
    <div className="jg-checkpoint-bar" role="group" aria-label="Turn checkpoint actions">
      {shortId ? <span className="jg-checkpoint-id">ckpt {shortId}</span> : null}
      {onOpenReview ? (
        <button type="button" className="jg-ckpt-btn" onClick={onOpenReview}>
          <FileDiff size={12} aria-hidden="true" />
          <span>{diffLabel}</span>
        </button>
      ) : null}
      {onOpenRewind ? (
        <button type="button" className="jg-ckpt-btn jg-ckpt-warn" onClick={() => onOpenRewind(badge.checkpointId)}>
          <RotateCcw size={12} aria-hidden="true" />
          <span>{revertLabel}</span>
        </button>
      ) : null}
    </div>
  );
}

const RowView = memo(function RowView({
  agentName,
  row,
  onRetry,
  onOpenActivity,
  checkpoint,
  onOpenReview,
  onOpenRewind,
  onPopOutCode,
  onOpenBotSession,
}: {
  agentName: string;
  row: ChatRow;
  onRetry: (rowId: string) => void;
  onOpenActivity?: () => void;
  checkpoint?: TurnCheckpointBadge | null;
  onOpenReview?: () => void;
  onOpenRewind?: (checkpointId?: string) => void;
  onPopOutCode?: (lang: string, code: string) => void;
  onOpenBotSession?: (botId: string, targetSessionId?: string) => void;
}) {
  if (row.kind === 'failed') {
    return (
      <div className="nx-chat-row nx-chat-failed" data-message-id={row.id} role="alert">
        <span className="nx-chat-failed-text">Not sent: {row.message}</span>
        {retryable(row) ? <button type="button" className="nx-chat-retry" onClick={() => onRetry(row.id)}><RotateCw size={14} /> Retry</button> : null}
      </div>
    );
  }
  if (row.kind === 'message') {
    if (row.classification === 'alert') return <AlertPillRow row={row} onOpenActivity={onOpenActivity} />;
    // handoff rows grouped in Transcript
    if (row.role === 'user') {
      const isSteered = row.metadata?.steered === true;
      return (
        <div className={'nx-chat-row nx-chat-row-user' + (isSteered ? ' nx-chat-row-steered' : '')} data-message-id={row.id}>
          <div className="nx-chat-bubble">
            {isSteered ? <span className="nx-chat-steer-badge">Steered</span> : null}
            {row.images?.length ? <div className="nx-chat-attachments">{row.images.map((src, i) => <img key={i} src={src} alt={`attachment ${i + 1}`} />)}</div> : null}
            <div className="nx-chat-user-text">{row.content}</div>
          </div>
        </div>
      );
    }
    const coord = parseCoordinationMetadata(row.metadata, row.content);
    if (coord) {
      return <CoordinationCard messageId={row.id} model={coord} createdAt={row.createdAt} onOpenBotSession={onOpenBotSession} />;
    }
    const meta = row.metadata;
    const rowSpeaker =
      (typeof meta?.sender_name === 'string' && meta.sender_name.trim()) ||
      (typeof meta?.agent_name === 'string' && meta.agent_name.trim()) ||
      agentName;
    const rowRole =
      typeof meta?.sender_role === 'string' && meta.sender_role.trim() ? meta.sender_role.trim() : '';
    return (
      <div className="nx-chat-row nx-chat-row-assistant" data-message-id={row.id}>
        <div className="nx-chat-assistant-head">
          <img className="nx-chat-assistant-avatar" src="jaeger-mark.svg" alt="" width={24} height={24} />
          <span className="nx-chat-assistant-name">{rowSpeaker}</span>
          {rowRole ? <span className="nx-chat-meta-time">{rowRole}</span> : null}
        </div>
        {row.error ? <div className="nx-chat-inline-error">{row.error}</div> : null}
        {row.thinking ? <Reasoning text={row.thinking} /> : null}
        {row.tools?.length ? (
          <div className="nx-chat-tools">
            {row.tools.map((tool) => <ToolCard key={tool.callId} tool={tool} onOpenReview={onOpenReview} />)}
          </div>
        ) : null}
        {row.content ? <Markdown text={row.content} onPopOut={onPopOutCode} /> : null}
        {checkpoint ? <CheckpointPill badge={checkpoint} onOpenReview={onOpenReview} onOpenRewind={onOpenRewind} /> : null}
        <CopyMeta text={row.content} createdAt={row.createdAt} />
      </div>
    );
  }
  return (
    <ReplyView
      agentName={agentName}
      reply={row}
      onRetry={onRetry}
      checkpoint={checkpoint}
      onOpenReview={onOpenReview}
      onOpenRewind={onOpenRewind}
      onPopOutCode={onPopOutCode}
    />
  );
});

function retryable(row: ChatRow): boolean {
  return row.kind === 'failed' ? Boolean(row.prompt) : row.kind === 'reply' && row.status === 'failed' && Boolean(row.prompt);
}

function Reasoning({ text, open }: { text: string; open?: boolean }) {
  return (
    <details className="nx-chat-reasoning" open={open}>
      <summary>Reasoning</summary>
      <div className="nx-chat-reasoning-body"><Markdown text={text} className="nx-chat-markdown nx-chat-reasoning-text" /></div>
    </details>
  );
}

function ReplyView({
  agentName,
  reply,
  streaming,
  onRetry,
  checkpoint,
  onOpenReview,
  onOpenRewind,
  onPopOutCode,
  onOpenBotSession,
}: {
  agentName: string;
  reply: ReplyRow;
  streaming?: boolean;
  onRetry: (rowId: string) => void;
  checkpoint?: TurnCheckpointBadge | null;
  onOpenReview?: () => void;
  onOpenRewind?: (checkpointId?: string) => void;
  onPopOutCode?: (lang: string, code: string) => void;
  onOpenBotSession?: (botId: string, targetSessionId?: string) => void;
}) {
  return (
    <div
      className={`nx-chat-row nx-chat-row-assistant nx-chat-reply nx-chat-reply-${reply.status}${streaming ? ' nx-chat-reply-streaming' : ''}`}
      data-message-id={reply.id}
    >
      <div className="nx-chat-assistant-head">
        <img className="nx-chat-assistant-avatar" src="jaeger-mark.svg" alt="" width={24} height={24} />
        <span className="nx-chat-assistant-name">{agentName}</span>
      </div>
      {reply.reasoning ? <Reasoning text={reply.reasoning} open={streaming && !reply.answer} /> : null}
      {reply.tools.length ? (
        <div className="nx-chat-tools">
          {reply.tools.map((tool) => <ToolCard key={tool.callId} tool={tool} onOpenReview={onOpenReview} />)}
        </div>
      ) : null}
      {reply.answer ? <Markdown text={reply.answer} streaming={streaming} onPopOut={onPopOutCode} /> : null}
      {streaming ? <span className="nx-chat-caret" aria-hidden="true" /> : null}
      {!streaming && checkpoint ? <CheckpointPill badge={checkpoint} onOpenReview={onOpenReview} onOpenRewind={onOpenRewind} /> : null}
      {!streaming && reply.answer ? <CopyMeta text={reply.answer} /> : null}
      {reply.error ? (
        <div className="nx-chat-reply-error" role="alert">
          <span>{reply.error}</span>
          {retryable(reply) ? <button type="button" className="nx-chat-retry" onClick={() => onRetry(reply.id)}><RotateCw size={14} /> Retry</button> : null}
        </div>
      ) : null}
    </div>
  );
}


export function ToolCard({ tool, onOpenReview }: { tool: ToolCall; onOpenReview?: () => void }) {
  const [expanded, setExpanded] = useState(false);
  const label = tool.status === 'running' ? 'Running' : tool.status === 'error' ? 'Failed' : 'Done';
  const showPopOut = Boolean(onOpenReview && isWorkspaceFileTool(tool.tool));
  const argsSummary = hasDisplayArgs(tool.args)
    ? summarize(tool.args)
    : tool.argsDelta
      ? summarize(tool.argsDelta)
      : '';
  const durationLabel = formatToolDuration(tool.durationMs);
  const formattedArgs = formatToolArgs(tool.args, tool.argsDelta);
  const files = extractToolFiles(tool.args);
  const hasDrawerContent = Boolean(formattedArgs || tool.output || tool.error || files.length > 0 || durationLabel);
  const drawerId = 'nx-tool-drawer-' + tool.callId.replace(/[^a-zA-Z0-9_-]/g, '_');

  return (
    <div className={'nx-chat-tool nx-chat-tool-' + tool.status + (expanded ? ' nx-chat-tool-expanded' : '')}>
      <div className="nx-chat-tool-header">
        <button
          type="button"
          className="nx-chat-tool-toggle"
          aria-expanded={expanded}
          aria-controls={drawerId}
          onClick={() => setExpanded((v) => !v)}
        >
          <span className="nx-chat-tool-chevron" aria-hidden="true">
            {expanded ? <ChevronDown size={12} /> : <ChevronRight size={12} />}
          </span>
          <span className="nx-chat-tool-icon" aria-hidden="true"><Wrench size={13} /></span>
          <span className="nx-chat-tool-name">{tool.tool}</span>
          <span className="nx-chat-tool-status">{tool.status === 'running' ? <span className="nx-chat-spinner" /> : null}{label}</span>
          {durationLabel ? <span className="nx-chat-tool-duration">{durationLabel}</span> : null}
          {argsSummary && tool.status === 'running' ? <span className="nx-chat-tool-detail">{argsSummary}</span> : null}
          {tool.status !== 'running' && tool.output ? <span className="nx-chat-tool-detail">{summarize(tool.output)}</span> : null}
          {tool.status !== 'running' && !tool.output && tool.error ? <span className="nx-chat-tool-detail nx-chat-tool-error-inline">{summarize(tool.error)}</span> : null}
        </button>
        {showPopOut ? (
          <button type="button" className="jg-popout-btn" onClick={onOpenReview} aria-label={'Inspect ' + tool.tool + ' in right panel'}>
            <PanelRight size={11} aria-hidden="true" />
            <span>Open in right panel</span>
          </button>
        ) : null}
      </div>
      {expanded ? (
        <div id={drawerId} className="nx-chat-tool-drawer" role="region" aria-label={tool.tool + ' details'}>
          <div className="nx-chat-tool-meta">
            <span>Status: {label}</span>
            {durationLabel ? <span>Duration: {durationLabel}</span> : null}
            {tool.callId && !tool.callId.startsWith('__streaming_step_') ? <span className="nx-chat-tool-callid">{tool.callId}</span> : null}
          </div>
          {files.length > 0 ? (
            <div className="nx-chat-tool-section">
              <div className="nx-chat-tool-section-label">Files</div>
              <div className="nx-chat-tool-files">
                {files.map((f) => <code key={f} className="nx-chat-tool-file-chip">{f}</code>)}
              </div>
            </div>
          ) : null}
          {formattedArgs ? (
            <div className="nx-chat-tool-section">
              <div className="nx-chat-tool-section-label">Arguments</div>
              <pre className="nx-chat-tool-pre">{formattedArgs}</pre>
            </div>
          ) : null}
          {tool.output ? (
            <div className="nx-chat-tool-section">
              <div className="nx-chat-tool-section-label">Output</div>
              <pre className="nx-chat-tool-pre">{tool.output}</pre>
            </div>
          ) : null}
          {tool.error ? (
            <div className="nx-chat-tool-section">
              <div className="nx-chat-tool-section-label nx-chat-tool-section-label-error">Error</div>
              <pre className="nx-chat-tool-pre nx-chat-tool-pre-error">{tool.error}</pre>
            </div>
          ) : null}
          {!hasDrawerContent ? <div className="nx-chat-tool-empty">No additional details recorded.</div> : null}
        </div>
      ) : null}
    </div>
  );
}

