// P2-1 Context meter + manual compact popover for the active chat session.
import { useEffect, useMemo, useRef, useState } from 'react';
import { Minimize2, RotateCcw } from 'lucide-react';
import type { ChatController } from './controller.ts';
import type { ChatState } from './state.ts';
import { estimateContextUsage, summarizeCompressResult } from './context-helpers.ts';

export function ContextMeter({
  state,
  controller,
  disabled,
  onOpenRewind,
}: {
  state: ChatState;
  controller: ChatController;
  disabled?: boolean;
  onOpenRewind: () => void;
}) {
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [status, setStatus] = useState('');
  const wrapRef = useRef<HTMLDivElement>(null);

  const activeModel = useMemo(() => {
    const id = state.routing?.primary || state.health?.model || '';
    if (!id) return undefined;
    return state.models.find((m) => m.id === id);
  }, [state.models, state.routing?.primary, state.health?.model]);
  const usage = useMemo(
    () => estimateContextUsage(state.rows, state.pending, activeModel?.capabilities?.context_tokens),
    [state.rows, state.pending, activeModel?.capabilities?.context_tokens],
  );

  useEffect(() => {
    setStatus('');
    setOpen(false);
  }, [state.sessionId]);

  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        e.preventDefault();
        setOpen(false);
      }
    };
    const onClick = (e: MouseEvent) => {
      if (wrapRef.current && !wrapRef.current.contains(e.target as Node)) setOpen(false);
    };
    window.addEventListener('keydown', onKey);
    window.addEventListener('mousedown', onClick);
    return () => {
      window.removeEventListener('keydown', onKey);
      window.removeEventListener('mousedown', onClick);
    };
  }, [open]);

  if (!state.sessionId) return null;

  async function handleCompact() {
    if (!state.sessionId || busy || state.pending || disabled) return;
    setBusy(true);
    setStatus('Compacting session context…');
    try {
      const res = await controller.compressSession(state.sessionId);
      if (!res) setStatus('Manual compaction is unavailable on this gateway.');
      else setStatus(summarizeCompressResult(res));
    } catch (e) {
      setStatus(e instanceof Error ? e.message : 'Could not compact session context.');
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="nx-chat-ctx" ref={wrapRef}>
      <button
        type="button"
        className="nx-chat-ctx-btn"
        data-level={usage.level}
        aria-expanded={open}
        aria-label={`Context usage: ${usage.detail}`}
        title={usage.detail}
        onClick={() => setOpen((v) => !v)}
      >
        <span className="nx-chat-ctx-bar" aria-hidden="true">
          <span className="nx-chat-ctx-fill" style={{ width: `${Math.max(usage.usedTokens > 0 ? 4 : 0, usage.percent)}%` }} />
        </span>
        <span className="nx-chat-ctx-label">{usage.label}</span>
      </button>
      {open && (
        <div className="nx-chat-ctx-pop" role="dialog" aria-label="Session context">
          <div className="nx-chat-ctx-head">
            <strong>Context window</strong>
            <span className="nx-chat-ctx-pct" data-level={usage.level}>{usage.percent}%</span>
          </div>
          <div className="nx-chat-ctx-meter" aria-hidden="true">
            <div className="nx-chat-ctx-meter-fill" data-level={usage.level} style={{ width: `${usage.percent}%` }} />
          </div>
          <p className="nx-chat-ctx-detail">{usage.detail}</p>
          <p className="nx-chat-ctx-meta">
            {usage.messageCount} message{usage.messageCount === 1 ? '' : 's'}
            {activeModel?.label ? ` · ${activeModel.label}` : ''}
          </p>
          <div className="nx-chat-ctx-actions">
            <button
              type="button"
              className="nx-chat-ctx-action"
              disabled={busy || !!state.pending || disabled || usage.messageCount === 0}
              onClick={() => void handleCompact()}
            >
              <Minimize2 size={13} />
              <span>{busy ? 'Compacting…' : 'Compact context'}</span>
            </button>
            <button
              type="button"
              className="nx-chat-ctx-action"
              disabled={busy || !!state.pending || disabled}
              onClick={() => {
                setOpen(false);
                onOpenRewind();
              }}
            >
              <RotateCcw size={13} />
              <span>Rewind…</span>
            </button>
          </div>
          {status && <p className="nx-chat-ctx-status" role="status">{status}</p>}
        </div>
      )}
    </div>
  );
}
