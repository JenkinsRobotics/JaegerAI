/** Typed Nexus gateway client for JaegerAI's fail-closed Virtual Performer controller. */

export type PerformerMode = 'human_pilot' | 'co_pilot' | 'ai_pilot';
export type SignalSource = 'measured' | 'inferred' | 'animated';
export type TrackingChannel = 'face' | 'eyes' | 'head' | 'hands' | 'body' | 'voice';

export interface TrackingSignal {
  channel: TrackingChannel;
  source: SignalSource;
  confidence: number;
  device: string;
  updated_at: number;
}

export interface VirtualPerformerState {
  mode: PerformerMode;
  session_id: string;
  generation: number;
  muted: boolean;
  human_control: boolean;
  queued_count: number;
  pending_proposals: number;
  has_active_expression_track: boolean;
  tracking_signals: Record<TrackingChannel, TrackingSignal>;
}

interface PerformerResponse {
  ok: boolean;
  performer?: VirtualPerformerState;
  error?: string;
}

async function postPerformer(body: Record<string, unknown>, signal?: AbortSignal): Promise<VirtualPerformerState> {
  const res = await fetch('/v1/avatar/perform', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
    cache: 'no-store',
    signal,
  });
  const data = (await res.json().catch(() => ({}))) as PerformerResponse;
  if (!res.ok || !data.ok) {
    throw new Error(data.error || `Performer request failed (${res.status})`);
  }
  if (data.performer) {
    return data.performer;
  }
  if (body.op !== 'state') {
    return postPerformer({ op: 'state' }, signal);
  }
  throw new Error('Performer response missing state payload');
}

export function getAvatarPerformerState(signal?: AbortSignal): Promise<VirtualPerformerState> {
  return postPerformer({ op: 'state' }, signal);
}

export function setAvatarPerformerMode(mode: PerformerMode): Promise<VirtualPerformerState> {
  return postPerformer({ op: 'set_mode', mode });
}

export function overrideAvatarPerformer(reason = 'nexus_escape_latch'): Promise<VirtualPerformerState> {
  return postPerformer({ op: 'override', reason });
}

export function resumeAvatarPerformer(humanConfirmed = true): Promise<VirtualPerformerState> {
  return postPerformer({ op: 'resume', human_confirmed: humanConfirmed });
}
