// Smart conversation checkpoints for the side scroll rail.
// Keeps topicStretches() for backwards compatibility while supporting AI-generated
// dynamic project/milestone checkpoints merged with user-pinned checkpoints.
import type { SmartCheckpoint } from './agent.ts';

const common = new Set('a an and are as at be can change check could do does for from have how i in into is it its just like make me my need now of on or our please should so some that the their them then there these they this to up use want was we what when which will with would you your'.split(' '));

export type Topic = {
  start: number;
  title: string;
  excerpt: string;
  turns: number;
  id?: string;
  messageId?: number;
  project?: string;
  summary?: string;
  pinned?: boolean;
  auto?: boolean;
};

export function topicStretches(messages: readonly { role: string; text: string; id?: number }[]): Topic[] {
  const topics: Topic[] = [];
  let previous = new Set<string>();
  let first = new Set<string>();
  messages.forEach((m, start) => {
    if (m.role !== 'user') return;
    const excerpt = m.text.trim().replace(/\s+/g, ' ');
    const words = (excerpt.toLowerCase().match(/[\p{L}\p{N}_-]+/gu) || []).filter(w => !common.has(w));
    const keys = new Set(words.slice(0, 30));
    const latest = topics.at(-1);
    const same = [...keys].filter(w => previous.has(w) || first.has(w)).length;
    const followUp = /^(yes|yeah|okay|ok|continue|go ahead|try again|tell me more|do it|why|how so)[.!? ]*$/i.test(excerpt);
    if (latest && (latest.excerpt === excerpt || followUp || (same > 0 && same / Math.max(1, Math.min(keys.size, previous.size || first.size)) >= .3))) {
      latest.turns++;
    } else {
      const phrase = excerpt.replace(/^(?:can you|could you|please|i want (?:you )?to)\s+/i, '').split(/(?:[.!?]\s|\n)/)[0];
      const short = phrase.split(' ').slice(0, 8).join(' ');
      topics.push({
        start,
        messageId: m.id,
        excerpt,
        turns: 1,
        title: short ? short[0].toUpperCase() + short.slice(1) + (short.length < phrase.length ? '…' : '') : 'Attachment',
      });
      first = keys;
    }
    if (keys.size && !followUp) previous = keys;
  });
  return topics;
}

/** Map Gateway AI/pinned checkpoints onto currently loaded chat messages (retaining older unloaded checkpoints for jump-to-load). */
export function resolveCheckpoints(
  messages: readonly { role: string; text: string; id?: number }[],
  checkpoints: readonly SmartCheckpoint[],
): Topic[] {
  if (!checkpoints.length) return topicStretches(messages);
  const indexById = new Map<number, number>();
  messages.forEach((m, idx) => {
    if (typeof m.id === 'number') indexById.set(m.id, idx);
  });
  return checkpoints.map(cp => {
    const idx = indexById.get(cp.message_id);
    return {
      id: cp.id,
      messageId: cp.message_id,
      start: idx !== undefined ? idx : -1,
      title: cp.title,
      project: cp.project || 'General',
      summary: cp.summary || '',
      excerpt: cp.summary || cp.title,
      turns: Math.max(1, cp.turns || 1),
      pinned: Boolean(cp.pinned),
      auto: Boolean(cp.auto),
    };
  });
}
