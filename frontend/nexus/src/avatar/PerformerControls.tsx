import { useCallback, useEffect, useState } from 'react';
import { ShieldAlert, ShieldCheck, User, Users, Sparkles } from 'lucide-react';
import {
  getAvatarPerformerState,
  overrideAvatarPerformer,
  resumeAvatarPerformer,
  setAvatarPerformerMode,
  type PerformerMode,
  type SignalSource,
  type TrackingChannel,
  type VirtualPerformerState,
} from '../gateway/performer';
import './performer-controls.css';

const MODES: { id: PerformerMode; label: string; hint: string }[] = [
  { id: 'human_pilot', label: 'Human Pilot', hint: 'Owner drives avatar; AI speech suppressed' },
  { id: 'co_pilot', label: 'Co-Pilot', hint: 'Shared performance with instant Escape override' },
  { id: 'ai_pilot', label: 'AI Pilot', hint: 'Approval-gated AI speech & expression cues' },
];

const CHANNELS: TrackingChannel[] = ['face', 'eyes', 'head', 'hands', 'body', 'voice'];

function sourceLabel(src: SignalSource): string {
  if (src === 'measured') return 'Measured';
  if (src === 'inferred') return 'Inferred';
  return 'Animated';
}

export function PerformerControls() {
  const [state, setState] = useState<VirtualPerformerState | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  const refresh = useCallback(async (signal?: AbortSignal) => {
    try {
      const next = await getAvatarPerformerState(signal);
      setState(next);
      setError('');
    } catch (err) {
      if ((err as Error).name !== 'AbortError') {
        setError((err as Error).message);
      }
    }
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    void refresh(controller.signal);
    const id = setInterval(() => void refresh(controller.signal), 5000);
    return () => {
      controller.abort();
      clearInterval(id);
    };
  }, [refresh]);

  const handleOverride = useCallback(async () => {
    setBusy(true);
    setError('');
    try {
      const next = await overrideAvatarPerformer('escape_override_latch');
      setState(next);
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  }, []);

  // Shift+Escape triggers immediate fail-closed override latch anywhere in Live Office
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape' && e.shiftKey) {
        e.preventDefault();
        void handleOverride();
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [handleOverride]);

  async function handleMode(mode: PerformerMode) {
    if (busy || state?.mode === mode) return;
    setBusy(true);
    setError('');
    try {
      const next = await setAvatarPerformerMode(mode);
      setState(next);
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function handleResume() {
    if (busy) return;
    setBusy(true);
    setError('');
    try {
      const next = await resumeAvatarPerformer(true);
      setState(next);
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="vp-panel" aria-label="Virtual Performer Controls">
      <div className="vp-head">
        <div className="vp-title-group">
          <span className="vp-title">Virtual Performer</span>
          {state && (
            <span className={`vp-latch-badge ${state.muted ? 'is-muted' : 'is-armed'}`}>
              {state.muted ? 'Override Latched (Muted)' : state.human_control ? 'Human Control' : 'AI Armed'}
              {' · '}gen {state.generation}
            </span>
          )}
        </div>

        <div className="vp-actions">
          {state?.muted ? (
            <button
              type="button"
              className="vp-btn vp-btn-resume"
              disabled={busy}
              onClick={() => void handleResume()}
            >
              <ShieldCheck size={14} aria-hidden="true" />
              Resume AI (Confirm)
            </button>
          ) : (
            <button
              type="button"
              className="vp-btn vp-btn-override"
              disabled={busy || !state}
              onClick={() => void handleOverride()}
              title="Immediate fail-closed mute + clear queue (Shift+Esc)"
            >
              <ShieldAlert size={14} aria-hidden="true" />
              Escape Override (Shift+Esc)
            </button>
          )}
        </div>
      </div>

      <div className="vp-mode-row" role="radiogroup" aria-label="Performer pilot mode">
        {MODES.map((m) => {
          const active = state?.mode === m.id;
          return (
            <button
              key={m.id}
              type="button"
              role="radio"
              aria-checked={active}
              title={m.hint}
              disabled={busy || !state}
              className={`vp-mode-btn${active ? ' is-active' : ''}`}
              onClick={() => void handleMode(m.id)}
            >
              {m.id === 'human_pilot' && <User size={13} aria-hidden="true" />}
              {m.id === 'co_pilot' && <Users size={13} aria-hidden="true" />}
              {m.id === 'ai_pilot' && <Sparkles size={13} aria-hidden="true" />}
              <span>{m.label}</span>
            </button>
          );
        })}
      </div>

      {state && (
        <div className="vp-signals" aria-label="Tracking signal provenance">
          {CHANNELS.map((ch) => {
            const sig = state.tracking_signals?.[ch];
            if (!sig) return null;
            const pct = Math.round(Math.max(0, Math.min(1, sig.confidence)) * 100);
            return (
              <div key={ch} className={`vp-signal-chip src-${sig.source}`} title={`${ch}: ${sig.source} (${sig.device || 'none'})`}>
                <span className="vp-signal-name">{ch}</span>
                <span className="vp-signal-src">{sourceLabel(sig.source)}</span>
                <span className="vp-signal-pct">{pct}%</span>
              </div>
            );
          })}
        </div>
      )}

      {error && (
        <div className="vp-error" role="alert">
          {error}
        </div>
      )}
    </section>
  );
}
