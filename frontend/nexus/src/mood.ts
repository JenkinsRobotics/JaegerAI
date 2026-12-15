// What the face shows for an agent event: its feeling while it lasts, else what the agent is doing.
// Critically, terminal events (`done`, `reset`) always clear active work/thinking states so no avatar
// can ever remain stuck in a `thinking` expression when a turn finishes without voice playback.
export function moodFor(e: { event?: string; text?: string; phase?: string }, feeling: string): string | null {
  if (e.event === 'feeling' && e.text) return e.text;
  if (e.event === 'done' || e.event === 'reset') return 'neutral';
  if (e.event === 'thinking') return 'thinking';
  if (e.event === 'tool' && e.phase === 'running') return 'thinking';
  if (e.event !== 'state') return null;
  const t = (e.text || '').toLowerCase();
  if (t === 'thinking' || t.startsWith('reviewing ') || t.startsWith('using ') || t.startsWith('running ')) return 'thinking';
  if (t === 'hearing you' || t === 'listening') return 'listening';
  if (t === 'speaking') return feeling || 'neutral';
  return 'neutral';
}
