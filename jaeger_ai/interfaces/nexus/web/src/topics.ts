// Consecutive turns form one stretch. Returning to an earlier subject starts another stretch.
const common = new Set('a an and are as at be can change check could do does for from have how i in into is it its just like make me my need now of on or our please should so some that the their them then there these they this to up use want was we what when which will with would you your'.split(' '));
export type Topic = { start: number; title: string; excerpt: string; turns: number };

export function topicStretches(messages: readonly {role: string; text: string}[]): Topic[] {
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
      topics.push({start, excerpt, turns: 1, title: short ? short[0].toUpperCase() + short.slice(1) + (short.length < phrase.length ? '…' : '') : 'Attachment'});
      first = keys;
    }
    if (keys.size && !followUp) previous = keys;
  });
  return topics;
}
