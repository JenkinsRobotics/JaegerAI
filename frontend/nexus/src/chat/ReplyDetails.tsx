import { useState } from 'react';
import { Check, Copy, FileDiff, RotateCcw } from 'lucide-react';
import type { MessageRow } from './state.ts';
import type { TurnCheckpointBadge } from './live-plan.ts';
import { summarizeAlertPill } from './routine-filter.ts';

export function ModelReceipt({value}: {value:unknown}) {
  if (!value || typeof value !== 'object') return null;
  const {requested_model, served_model, resolved_model, task_route, fallback_occurred, hinted_skills, adapter_effort} = value as Record<string, unknown>;
  const served = typeof served_model === 'string' && served_model;
  const hints = Array.isArray(hinted_skills) ? hinted_skills.filter(v => typeof v === 'string').slice(0,3) : [];
  const id = served || resolved_model;
  if (typeof id !== 'string' || !id) return null;
  return <small className="nx-chat-meta-time" style={{whiteSpace:'normal', overflowWrap:'anywhere'}}>
    {served ? 'Served by ' : 'Routed to '}{id}
    {typeof adapter_effort === 'string' && adapter_effort && ' · Effort ' + adapter_effort}
    {typeof task_route === 'string' && !['default','client','session_override'].includes(task_route) && ' · ' + task_route}
    {fallback_occurred === true && ' · fallback'}
    {hints.length > 0 && ' · Suggested skills ' + hints.join(', ')}
    {typeof requested_model === 'string' && requested_model && requested_model !== id && !(requested_model === resolved_model && requested_model.endsWith(':'+id)) && ' · requested ' + requested_model}
  </small>;
}

function formatTime(ms?: number): string {
  if (!ms) return '';
  try {
    return new Date(ms).toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' });
  } catch {
    return '';
  }
}

export function CopyMeta({ text, createdAt }: { text: string; createdAt?: number }) {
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

export function AlertPillRow({ row, onOpenActivity }: { row: MessageRow; onOpenActivity?: () => void }) {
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

export function CheckpointPill({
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
      {onOpenRewind && badge.checkpointId ? (
        <button type="button" className="jg-ckpt-btn jg-ckpt-warn" onClick={() => onOpenRewind(badge.checkpointId)}>
          <RotateCcw size={12} aria-hidden="true" />
          <span>{revertLabel}</span>
        </button>
      ) : null}
    </div>
  );
}
