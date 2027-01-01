import type { VoiceDoor } from './voiceSessionClient.ts';

// Only a fresh native request can start the microphone. Navigating to Voice alone never does.
let pending: { door: VoiceDoor; until: number } | undefined;

export function requestHomeVoice(source?: string, now = Date.now()) {
  pending = { door: source === 'ios_lock_widget' ? source : 'ios_action_button', until: now + 12000 };
}

export function takeHomeVoice(now = Date.now()): VoiceDoor | undefined {
  const request = pending;
  pending = undefined;
  if (request && request.until > now) return request.door;
}
