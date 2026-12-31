import './status-ring.css';
import type { VoiceDuplexMode, VoiceState } from './voiceSessionClient';

export interface StatusRingProps {
  state: VoiceState;
  duplex?: VoiceDuplexMode;
  teammateId?: string | null;
}

const STATE_LABELS: Record<VoiceState, string> = {
  off: 'Voice off',
  listening: 'Listening',
  thinking: 'Thinking',
  speaking: 'Speaking',
  working: 'Working',
};

export function StatusRing({ state, duplex = 'half_duplex', teammateId }: StatusRingProps) {
  const label = STATE_LABELS[state] ?? 'Voice off';
  const duplexLabel = duplex === 'full_duplex' ? 'Full duplex' : 'Half duplex';
  return (
    <span
      className="jaeger-status-ring"
      data-state={state}
      data-duplex={duplex}
      role="status"
      aria-live="polite"
      aria-label={`${label} (${duplexLabel})`}
    >
      <span className="jaeger-status-ring__dot" aria-hidden="true" />
      <span className="jaeger-status-ring__label">
        {teammateId ? `${label} · ${teammateId}` : label}
      </span>
      {state !== 'off' && (
        <span className="jaeger-status-ring__duplex">{duplexLabel}</span>
      )}
    </span>
  );
}
