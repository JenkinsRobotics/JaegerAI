// Pure helpers for chat search and the branches view: excerpt highlighting, one row per matching chat,
// and a lineage laid out root-first. No network here; the gateway client fetches, these only shape.
import type { ChatSearchHit, LineageNode, SessionLineage } from '../gateway/index.ts';

export type ExcerptPart = { text: string; hit: boolean };

/** Split a Gateway search excerpt into plain and matched parts. The FTS snippet marks matches with [brackets]. */
export function excerptParts(excerpt: string): ExcerptPart[] {
  const parts: ExcerptPart[] = [];
  const re = /\[([^\[\]]*)\]/g;
  let last = 0;
  for (let m = re.exec(excerpt); m; m = re.exec(excerpt)) {
    if (m.index > last) parts.push({ text: excerpt.slice(last, m.index), hit: false });
    if (m[1]) parts.push({ text: m[1], hit: true });
    last = m.index + m[0].length;
  }
  if (last < excerpt.length) parts.push({ text: excerpt.slice(last), hit: false });
  return parts.length ? parts : [{ text: excerpt, hit: false }];
}

export type ChatSearchGroup = { sessionId: string; title: string; hits: ChatSearchHit[] };

/** One group per chat, in the Gateway's rank order (best chat first), at most `perChat` excerpts each. */
export function groupHits(hits: ChatSearchHit[], perChat = 2, maxChats = 8): ChatSearchGroup[] {
  const groups = new Map<string, ChatSearchGroup>();
  for (const hit of hits) {
    let group = groups.get(hit.sessionId);
    if (!group) {
      if (groups.size >= maxChats) continue;
      group = { sessionId: hit.sessionId, title: hit.sessionTitle || 'Untitled', hits: [] };
      groups.set(hit.sessionId, group);
    }
    if (group.hits.length < perChat) group.hits.push(hit);
  }
  return [...groups.values()];
}

export type LineageRow = LineageNode & { relation: 'ancestor' | 'current' | 'branch'; depth: number };

/** Root first, then each parent down to the open chat, then its direct branches one level deeper. */
export function lineageRows(lineage: SessionLineage): LineageRow[] {
  const ancestors = [...lineage.ancestors].reverse();
  const rows: LineageRow[] = ancestors.map((node, depth) => ({ ...node, relation: 'ancestor', depth }));
  const depth = ancestors.length;
  rows.push({ ...lineage.session, relation: 'current', depth });
  for (const child of lineage.children) rows.push({ ...child, relation: 'branch', depth: depth + 1 });
  return rows;
}
