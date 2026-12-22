// P2-1 + Pillar 4: Transparent Active Context Drawer + manual compact / rewind / new thread.
import { useEffect, useMemo, useRef, useState } from 'react';
import { Layers, Minimize2, Plus, RotateCcw, Trash2 } from 'lucide-react';
import type { SessionContextItem, SessionContextSnapshot } from '../gateway/index.ts';
import type { ChatController } from './controller.ts';
import type { ChatState } from './state.ts';
import { estimateContextUsage, summarizeCompressResult } from './context-helpers.ts';

const KIND_LABELS: Record<string, string> = {
  system: 'Core',
  rule: 'Rule',
  memory: 'Memory',
  skill: 'Skill',
  file: 'File',
};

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
  const [ctx, setCtx] = useState<SessionContextSnapshot | null>(null);
  const [loadingCtx, setLoadingCtx] = useState(false);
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
    setCtx(null);
  }, [state.sessionId]);

  useEffect(() => {
    if (!open || !state.sessionId) return;
    let alive = true;
    setLoadingCtx(true);
    void controller
      .getSessionContext(state.sessionId)
      .then((snap) => {
        if (alive && snap) setCtx(snap);
      })
      .catch(() => undefined)
      .finally(() => {
        if (alive) setLoadingCtx(false);
      });
    return () => {
      alive = false;
    };
  }, [open, state.sessionId, controller]);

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

  async function handleToggleItem(item: SessionContextItem) {
    if (!state.sessionId || !ctx || busy || !item.removable) return;
    setBusy(true);
    setStatus('');
    const nextDisabled = item.enabled
      ? [...ctx.disabledIds, item.id]
      : ctx.disabledIds.filter((id) => id !== item.id);
    try {
      const updated = await controller.updateSessionContext(state.sessionId, { disabledIds: nextDisabled });
      if (updated) setCtx(updated);
    } catch (e) {
      setStatus(e instanceof Error ? e.message : 'Could not update session context.');
    } finally {
      setBusy(false);
    }
  }

  async function handleRemoveFile(item: SessionContextItem) {
    if (!state.sessionId || !ctx || busy || item.kind !== 'file') return;
    setBusy(true);
    setStatus('');
    const targetPath = item.path || item.label;
    const nextFiles = ctx.attachedFiles.filter((p) => p !== targetPath);
    const nextDisabled = ctx.disabledIds.filter((id) => id !== item.id);
    try {
      const updated = await controller.updateSessionContext(state.sessionId, {
        attachedFiles: nextFiles,
        disabledIds: nextDisabled,
      });
      if (updated) setCtx(updated);
    } catch (e) {
      setStatus(e instanceof Error ? e.message : 'Could not remove attached file.');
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
        aria-label={`Active context: ${usage.detail}`}
        title={`Active context · ${usage.detail}`}
        onClick={() => setOpen((v) => !v)}
      >
        <Layers size={12} aria-hidden="true" />
        <span className="nx-chat-ctx-bar" aria-hidden="true">
          <span className="nx-chat-ctx-fill" style={{ width: `${Math.max(usage.usedTokens > 0 ? 4 : 0, usage.percent)}%` }} />
        </span>
        <span className="nx-chat-ctx-label">{usage.label}</span>
      </button>
      {open && (
        <div className="nx-chat-ctx-pop nx-chat-ctx-drawer" role="dialog" aria-label="Active session context">
          <div className="nx-chat-ctx-head">
            <strong>Active Context</strong>
            <span className="nx-chat-ctx-pct" data-level={usage.level}>{usage.percent}%</span>
          </div>
          <div className="nx-chat-ctx-meter" aria-hidden="true">
            <div className="nx-chat-ctx-meter-fill" data-level={usage.level} style={{ width: `${usage.percent}%` }} />
          </div>
          <p className="nx-chat-ctx-detail">{usage.detail}</p>
          <p className="nx-chat-ctx-meta">
            {usage.messageCount} message{usage.messageCount === 1 ? '' : 's'}
            {ctx ? ` · ${ctx.activeCount}/${ctx.totalCount} sources active` : ''}
            {activeModel?.label ? ` · ${activeModel.label}` : ''}
          </p>
          <div className="nx-chat-ctx-sources" role="list" aria-label="Injected context sources">
            {loadingCtx && !ctx && <p className="nx-chat-ctx-meta">Inspecting active context…</p>}
            {ctx?.items.map((item) => (
              <div className="nx-chat-ctx-row" role="listitem" key={item.id} data-disabled={!item.enabled || undefined}>
                <div className="nx-chat-ctx-row-info">
                  <span className="nx-chat-ctx-kind">{KIND_LABELS[item.kind] || item.kind}</span>
                  <span className="nx-chat-ctx-name" title={item.path || item.label}>{item.label}</span>
                  <span className="nx-chat-ctx-tok">~{item.estTokens}t</span>
                </div>
                <div className="nx-chat-ctx-row-ctrl">
                  {item.kind === 'file' && (
                    <button
                      type="button"
                      className="nx-chat-ctx-rm"
                      aria-label={`Remove ${item.label}`}
                      disabled={busy}
                      onClick={() => void handleRemoveFile(item)}
                    >
                      <Trash2 size={12} />
                    </button>
                  )}
                  <button
                    type="button"
                    role="switch"
                    aria-checked={item.enabled}
                    aria-label={`${item.enabled ? 'Disable' : 'Enable'} ${item.label}`}
                    className="nx-chat-ctx-toggle"
                    disabled={busy || !item.removable}
                    onClick={() => void handleToggleItem(item)}
                  >
                    {item.enabled ? 'On' : 'Off'}
                  </button>
                </div>
              </div>
            ))}
          </div>
          <div className="nx-chat-ctx-actions">
            <button
              type="button"
              className="nx-chat-ctx-action"
              disabled={busy || !!state.pending || disabled}
              onClick={() => {
                setOpen(false);
                void controller.newSession();
              }}
            >
              <Plus size={13} />
              <span>New thread</span>
            </button>
            <button
              type="button"
              className="nx-chat-ctx-action"
              disabled={busy || !!state.pending || disabled || usage.messageCount === 0}
              onClick={() => void handleCompact()}
            >
              <Minimize2 size={13} />
              <span>{busy ? 'Compacting…' : 'Compact'}</span>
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
              <span>Rewind</span>
            </button>
          </div>
          {status && <p className="nx-chat-ctx-status" role="status">{status}</p>}
        </div>
      )}
    </div>
  );
}
