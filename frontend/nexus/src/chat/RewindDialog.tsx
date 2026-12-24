// P2-1 Session rewind dialog: restore a workspace shadow checkpoint and/or trim conversation turns.
import { useEffect, useMemo, useState } from 'react';
import { RotateCcw, X } from 'lucide-react';
import type { SessionDiffInfo } from '../gateway/index.ts';
import type { ChatController } from './controller.ts';
import type { ChatState } from './state.ts';
import { rewindableMessages, summarizeRewindResult } from './context-helpers.ts';

function formatCheckpointTime(ts: number): string {
  if (!ts) return '';
  const ms = ts < 1e12 ? ts * 1000 : ts;
  try {
    return new Date(ms).toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' });
  } catch {
    return '';
  }
}

export function RewindDialog({
  state,
  controller,
  initialCheckpointId = '',
  onClose,
}: {
  state: ChatState;
  controller: ChatController;
  initialCheckpointId?: string;
  onClose: () => void;
}) {
  const sessionId = state.sessionId;
  const turns = useMemo(() => rewindableMessages(state.rows), [state.rows]);
  const [diff, setDiff] = useState<SessionDiffInfo | null>(null);
  const [loadingDiff, setLoadingDiff] = useState(true);
  const [selectedCheckpoint, setSelectedCheckpoint] = useState<string>(initialCheckpointId);
  const [selectedMessageId, setSelectedMessageId] = useState<number | null>(null);
  const [busy, setBusy] = useState(false);
  const [status, setStatus] = useState('');
  const [error, setError] = useState('');

  useEffect(() => {
    let alive = true;
    setLoadingDiff(true);
    setError('');
    setStatus('');
    if (!sessionId) {
      setDiff(null);
      setLoadingDiff(false);
      return;
    }
    void controller.getSessionDiff(sessionId).then((res) => {
      if (!alive) return;
      setDiff(res);
      if (initialCheckpointId && res?.checkpoints.some((c) => c.checkpointId === initialCheckpointId)) {
        setSelectedCheckpoint(initialCheckpointId);
      }
      setLoadingDiff(false);
    });
    return () => { alive = false; };
  }, [controller, sessionId, initialCheckpointId]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape' && !busy) {
        e.preventDefault();
        onClose();
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [busy, onClose]);

  if (!sessionId) return null;

  const canRewind = !busy && !state.pending && (selectedCheckpoint !== '' || selectedMessageId !== null);

  async function handleRewind() {
    if (!sessionId || !canRewind) return;
    setBusy(true);
    setError('');
    setStatus('Rewinding session…');
    try {
      const res = await controller.rewindSession(sessionId, {
        ...(selectedCheckpoint ? { checkpointId: selectedCheckpoint } : {}),
        ...(selectedMessageId !== null ? { messageId: selectedMessageId } : {}),
      });
      if (!res) {
        setStatus('');
        setError('Session rewind is unavailable on this gateway.');
      } else if (!res.ok) {
        setStatus('');
        setError(res.error || 'Could not rewind session.');
      } else {
        setStatus(summarizeRewindResult(res));
        setSelectedCheckpoint('');
        setSelectedMessageId(null);
      }
    } catch (e) {
      setStatus('');
      setError(e instanceof Error ? e.message : 'Could not rewind session.');
    } finally {
      setBusy(false);
    }
  }

  return (
    <div
      className="nx-chat-modal-backdrop"
      role="presentation"
      onClick={(e) => {
        if (e.target === e.currentTarget && !busy) onClose();
      }}
    >
      <div className="nx-chat-rewind" role="dialog" aria-modal="true" aria-label="Rewind session">
        <div className="nx-chat-rewind-head">
          <div className="nx-chat-rewind-title">
            <RotateCcw size={15} />
            <strong>Rewind session</strong>
          </div>
          <button type="button" className="nx-chat-rewind-close" aria-label="Close rewind dialog" disabled={busy} onClick={onClose}>
            <X size={16} />
          </button>
        </div>

        <p className="nx-chat-rewind-note">
          Restore workspace files to a shadow checkpoint, trim conversation messages after a selected turn, or both.
        </p>

        <section className="nx-chat-rewind-sec" aria-label="Workspace checkpoints">
          <div className="nx-chat-rewind-sec-head">
            <span>Workspace checkpoints</span>
            {diff && diff.changedFiles.length > 0 && (
              <small>{diff.changedFiles.length} changed file{diff.changedFiles.length === 1 ? '' : 's'}</small>
            )}
          </div>
          {loadingDiff ? (
            <p className="nx-chat-rewind-empty">Loading workspace checkpoints…</p>
          ) : !diff ? (
            <p className="nx-chat-rewind-empty">Checkpoint info is unavailable on this gateway.</p>
          ) : diff.checkpoints.length === 0 ? (
            <p className="nx-chat-rewind-empty">No workspace shadow checkpoints yet for this session.</p>
          ) : (
            <div className="nx-chat-rewind-list">
              <label className="nx-chat-rewind-option">
                <input
                  type="radio"
                  name="nx-rewind-cp"
                  checked={selectedCheckpoint === ''}
                  onChange={() => setSelectedCheckpoint('')}
                />
                <span>Keep current workspace files</span>
              </label>
              {diff.checkpoints.map((cp) => (
                <label key={cp.checkpointId} className="nx-chat-rewind-option">
                  <input
                    type="radio"
                    name="nx-rewind-cp"
                    checked={selectedCheckpoint === cp.checkpointId}
                    onChange={() => setSelectedCheckpoint(cp.checkpointId)}
                  />
                  <span className="nx-chat-rewind-opt-text">
                    <strong>{cp.label}</strong>
                    <small>{cp.checkpointId}{cp.timestamp ? ` · ${formatCheckpointTime(cp.timestamp)}` : ''}</small>
                  </span>
                </label>
              ))}
            </div>
          )}
        </section>

        <section className="nx-chat-rewind-sec" aria-label="Conversation turns">
          <div className="nx-chat-rewind-sec-head">
            <span>Keep conversation up to turn</span>
            {selectedMessageId !== null && (
              <button type="button" className="nx-chat-rewind-clear" onClick={() => setSelectedMessageId(null)}>
                Clear
              </button>
            )}
          </div>
          {turns.length === 0 ? (
            <p className="nx-chat-rewind-empty">No persisted conversation turns to rewind yet.</p>
          ) : (
            <div className="nx-chat-rewind-list">
              {[...turns].reverse().map((turn) => (
                <label key={turn.messageId} className="nx-chat-rewind-option">
                  <input
                    type="radio"
                    name="nx-rewind-turn"
                    checked={selectedMessageId === turn.messageId}
                    onChange={() => setSelectedMessageId(turn.messageId)}
                  />
                  <span className="nx-chat-rewind-opt-text">
                    <strong>{turn.role === 'user' ? 'You' : 'Jaeger'} · #{turn.messageId}</strong>
                    <small>{turn.preview}</small>
                  </span>
                </label>
              ))}
            </div>
          )}
        </section>

        {error && <p className="nx-chat-rewind-error" role="alert">{error}</p>}
        {status && <p className="nx-chat-rewind-status" role="status">{status}</p>}

        <div className="nx-chat-rewind-foot">
          <button type="button" className="nx-chat-rewind-cancel" disabled={busy} onClick={onClose}>
            Close
          </button>
          <button type="button" className="nx-chat-rewind-confirm" disabled={!canRewind} onClick={() => void handleRewind()}>
            {busy ? 'Rewinding…' : 'Rewind session'}
          </button>
        </div>
      </div>
    </div>
  );
}
