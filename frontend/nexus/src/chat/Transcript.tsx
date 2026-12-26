// The transcript: history, the reply being streamed (reasoning collapsed, tool cards, markdown), failed rows with Retry,
// a thinking indicator while the first token is awaited, auto-follow near the bottom and a "Jump to latest" button.
import { memo, useEffect, useLayoutEffect, useRef, useState, type UIEvent } from 'react';
import { Check, ChevronDown, Copy, FileDiff, PanelRight, RotateCcw, RotateCw, Wrench } from 'lucide-react';
import { Markdown } from './Markdown.tsx';
import { RequestCard } from './RequestCard.tsx';
import { summarize } from './format.ts';
import type { RequestDecision, SessionDiffInfo, SubagentRun } from '../gateway/index.ts';
import { summarizeAlertPill } from './routine-filter.ts';
import { groupTranscriptRows } from './handoffs.ts';
import { GroupedHandoffPill, LiveWorkingPill, SingleHandoffPill } from './HandoffIndicators.tsx';
import { isWorkspaceFileTool, resolveTurnCheckpointBadge, type TurnCheckpointBadge } from './live-plan.ts';
import type { ChatRow, ChatState, MessageRow, OpenRequest, ReplyDraft, ReplyRow, ToolCall } from './state.ts';

const NEAR_BOTTOM = 80;
const sessionScrollMemory = new Map<string, { scrollTop: number; pinned: boolean }>();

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
}) {
  const scroller = useRef<HTMLDivElement>(null);
  const [pinned, setPinned] = useState(true); // true while the view follows the newest content
  const stick = useRef(true);
  const programmaticScroll = useRef(false);
  const anchor = useRef<{ id: string; offset: number } | null>(null);
  const prevSessionRef = useRef<string | null>(state.sessionId);
  const pendingRestoreSid = useRef<string | null>(null);

  const setScrollTopProgrammatic = (el: HTMLDivElement, top: number) => {
    programmaticScroll.current = true;
    el.scrollTop = top;
    if (typeof requestAnimationFrame === 'function') {
      requestAnimationFrame(() => { programmaticScroll.current = false; });
    } else {
      setTimeout(() => { programmaticScroll.current = false; }, 0);
    }
  };

  const captureAnchor = (el: HTMLDivElement) => {
    const top = el.getBoundingClientRect().top;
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

  // Persist & restore per-session scroll position synchronously across session switches,
  // and finish restoring once async session history rows arrive.
  useLayoutEffect(() => {
    const el = scroller.current;
    const prevSid = prevSessionRef.current;
    if (prevSid && el) {
      sessionScrollMemory.set(prevSid, { scrollTop: el.scrollTop, pinned: stick.current });
    }
    prevSessionRef.current = state.sessionId;
    pendingRestoreSid.current = state.sessionId;
    if (!el || !state.sessionId) return;
    const saved = sessionScrollMemory.get(state.sessionId);
    if (saved) {
      stick.current = saved.pinned;
      setPinned(saved.pinned);
      anchor.current = null;
      if (state.rows.length > 0) {
        pendingRestoreSid.current = null;
        setScrollTopProgrammatic(el, saved.pinned ? el.scrollHeight : saved.scrollTop);
      }
    } else {
      stick.current = true;
      setPinned(true);
      anchor.current = null;
      pendingRestoreSid.current = null;
      setScrollTopProgrammatic(el, el.scrollHeight);
    }
  }, [state.sessionId]);

  useLayoutEffect(() => {
    const el = scroller.current;
    if (!el || !state.sessionId || pendingRestoreSid.current !== state.sessionId || state.rows.length === 0) return;
    const saved = sessionScrollMemory.get(state.sessionId);
    pendingRestoreSid.current = null;
    if (saved && !saved.pinned) {
      setScrollTopProgrammatic(el, saved.scrollTop);
    } else if (stick.current) {
      setScrollTopProgrammatic(el, el.scrollHeight);
    }
  }, [state.sessionId, state.rows.length]);

  const onScroll = (e: UIEvent<HTMLDivElement>) => {
    if (programmaticScroll.current) return;
    const el = e.currentTarget;
    const atBottom = el.scrollHeight - el.scrollTop - el.clientHeight < NEAR_BOTTOM;
    stick.current = atBottom;
    setPinned(atBottom);
    if (state.sessionId) {
      sessionScrollMemory.set(state.sessionId, { scrollTop: el.scrollTop, pinned: atBottom });
    }
    if (atBottom) anchor.current = null;
    else captureAnchor(el);
  };

  // Explicit user upward scroll intent immediately unpins so streaming never fights the user.
  const onWheel = (e: React.WheelEvent<HTMLDivElement>) => {
    if (e.deltaY < -2 && stick.current) {
      stick.current = false;
      setPinned(false);
      if (scroller.current) captureAnchor(scroller.current);
    }
  };

  // Follow new content while the person is at the bottom; leave the view alone once they have scrolled up.
  useLayoutEffect(() => {
    if (!stick.current) return;
    const el = scroller.current;
    if (el) setScrollTopProgrammatic(el, el.scrollHeight);
  }, [state.rows, state.pending]);

  // Preserve scroll anchor across viewport resizes, rotation, fold/unfold, and keyboard open/close.
  useEffect(() => {
    const el = scroller.current;
    if (!el) return;
    if (stick.current) setScrollTopProgrammatic(el, el.scrollHeight);
    if (typeof ResizeObserver === 'undefined') return;
    const ro = new ResizeObserver(() => {
      if (stick.current) {
        setScrollTopProgrammatic(el, el.scrollHeight);
        return;
      }
      const saved = anchor.current;
      if (!saved) return;
      const target = el.querySelector<HTMLElement>(`[data-message-id="${CSS.escape(saved.id)}"]`);
      if (!target) return;
      const top = el.getBoundingClientRect().top;
      const delta = (target.getBoundingClientRect().top - top) - saved.offset;
      if (Math.abs(delta) > 1) setScrollTopProgrammatic(el, el.scrollTop + delta);
    });
    ro.observe(el);
    return () => ro.disconnect();
  }, []);

  const jump = () => {
    const el = scroller.current;
    if (!el) return;
    el.scrollTo({ top: el.scrollHeight, behavior: 'smooth' });
    stick.current = true;
    anchor.current = null;
    setPinned(true);
    if (state.sessionId) {
      sessionScrollMemory.set(state.sessionId, { scrollTop: el.scrollHeight, pinned: true });
    }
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
      <div className="nx-chat-transcript" ref={scroller} onScroll={onScroll} onWheel={onWheel} role="log" aria-live="polite" aria-label="Conversation">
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
            />
          );
        })}
        {state.pending ? <ReplyView agentName={agentName} reply={draftToReply(state.pending)} streaming onRetry={onRetry} onOpenReview={onOpenReview} onPopOutCode={onPopOutCode} /> : null}
        {state.openRequest && onRespond ? <RequestCard request={state.openRequest} onRespond={onRespond} /> : null}
        {activeSubagents.length > 0 ? <LiveWorkingPill subagents={activeSubagents} onStop={onStopSubagent} onInspect={onOpenAgents} /> : null}
        {thinking ? <div className="nx-chat-thinking"><span className="nx-chat-dots"><i /><i /><i /></span>Thinking{state.turnState && state.turnState !== 'thinking' ? `: ${state.turnState}` : ''}…</div> : null}
      </div>
      {!pinned ? (
        <button type="button" className="nx-chat-jump jg-glass-material" onClick={jump}>
          <ChevronDown size={15} /> Jump to latest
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
}: {
  agentName: string;
  row: ChatRow;
  onRetry: (rowId: string) => void;
  onOpenActivity?: () => void;
  checkpoint?: TurnCheckpointBadge | null;
  onOpenReview?: () => void;
  onOpenRewind?: (checkpointId?: string) => void;
  onPopOutCode?: (lang: string, code: string) => void;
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
      return (
        <div className="nx-chat-row nx-chat-row-user" data-message-id={row.id}>
          <div className="nx-chat-bubble">
            {row.images?.length ? <div className="nx-chat-attachments">{row.images.map((src, i) => <img key={i} src={src} alt={`attachment ${i + 1}`} />)}</div> : null}
            <div className="nx-chat-user-text">{row.content}</div>
          </div>
        </div>
      );
    }
    return (
      <div className="nx-chat-row nx-chat-row-assistant" data-message-id={row.id}>
        <div className="nx-chat-assistant-head">
          <img className="nx-chat-assistant-avatar" src="jaeger-mark.svg" alt="" width={24} height={24} />
          <span className="nx-chat-assistant-name">{agentName}</span>
        </div>
        {row.error ? <div className="nx-chat-inline-error">{row.error}</div> : null}
        {row.thinking ? <Reasoning text={row.thinking} /> : null}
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
}: {
  agentName: string;
  reply: ReplyRow;
  streaming?: boolean;
  onRetry: (rowId: string) => void;
  checkpoint?: TurnCheckpointBadge | null;
  onOpenReview?: () => void;
  onOpenRewind?: (checkpointId?: string) => void;
  onPopOutCode?: (lang: string, code: string) => void;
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


function ToolCard({ tool, onOpenReview }: { tool: ToolCall; onOpenReview?: () => void }) {
  const label = tool.status === 'running' ? 'Running' : tool.status === 'error' ? 'Failed' : 'Done';
  const showPopOut = Boolean(onOpenReview && isWorkspaceFileTool(tool.tool));
  return (
    <div className={`nx-chat-tool nx-chat-tool-${tool.status}`}>
      <span className="nx-chat-tool-icon"><Wrench size={13} /></span>
      <span className="nx-chat-tool-name">{tool.tool}</span>
      <span className="nx-chat-tool-status">{tool.status === 'running' ? <span className="nx-chat-spinner" /> : null}{label}</span>
      {tool.args !== undefined && tool.status === 'running' ? <span className="nx-chat-tool-detail">{summarize(tool.args)}</span> : null}
      {tool.status !== 'running' && tool.output ? <span className="nx-chat-tool-detail">{summarize(tool.output)}</span> : null}
      {showPopOut ? (
        <button type="button" className="jg-popout-btn" onClick={onOpenReview} aria-label={`Inspect ${tool.tool} in right panel`}>
          <PanelRight size={11} aria-hidden="true" />
          <span>Open in right panel</span>
        </button>
      ) : null}
      {tool.error ? <span className="nx-chat-tool-error">{tool.error}</span> : null}
    </div>
  );
}

