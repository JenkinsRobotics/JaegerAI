// The chat's record of a conversation, built from the agent's events. Copied from Omni's screen; Jaeger AI's server
// (gateway.py) sends: user (a run started, typed here or anywhere else), delta (reply text as the Gateway streams it),
// assistant (the whole reply), tool, state, status, done, reset (a new chat). Omni's audio/feeling still work.
// Pure functions, so the screen and its tests share them.

type Phase = 'running' | 'completed' | 'failed' | 'unconfirmed';
export type FileChange = { path: string; added: number; removed: number; diff: string; truncated: boolean };
export type MediaItem = { kind: 'image' | 'video' | 'audio'; url: string; name?: string; mime?: string; title?: string; caption?: string; sizeBytes?: number };
export type ReplyVisual = {
  kind: 'mermaid' | 'artifact' | 'chart' | 'table';
  title?: string;
  caption?: string;
  source?: string;
  url?: string;
  fallback_text?: string;
  unit?: string;
  series?: Array<{ label: string; value: number }>;
};
export type Tool = { name: string; detail?: string; callId?: string; phase?: Phase; result?: string; durationMs?: number; thinking?: boolean; note?: boolean; fileChange?: FileChange };
export type Message = { id?: number; clientKey?: string; role: 'user' | 'assistant' | 'note'; text: string; tools: Tool[]; open: boolean; whole?: boolean; background?: boolean; pics?: string[]; media?: MediaItem[]; visuals?: ReplyVisual[] };
export type Chat = { messages: Message[]; busy: boolean; status: string; hasOlder?: boolean };
export type AgentEvent = { messages?: Message[]; hasOlder?: boolean; event?: string; text?: string; data?: unknown; callId?: string; phase?: Phase; durationMs?: number; fileChange?: FileChange; messageId?: number; pics?: string[]; media?: MediaItem[]; visuals?: ReplyVisual[] };

function mergeVisuals(prev?: ReplyVisual[], next?: ReplyVisual[]): ReplyVisual[] | undefined {
  if (!next?.length) return prev;
  const out = [...(prev ?? [])];
  const keyOf = (v: ReplyVisual) => `${v.kind}|${v.url ?? ''}|${(v.source ?? '').trim()}|${v.title ?? ''}`;
  const seen = new Set(out.map(keyOf));
  for (const item of next) {
    if (!item || typeof item.kind !== 'string') continue;
    const k = keyOf(item);
    if (!seen.has(k)) {
      seen.add(k);
      out.push(item);
    }
  }
  return out.length ? out : undefined;
}

function mergeMedia(prev?: MediaItem[], next?: MediaItem[]): MediaItem[] | undefined {
  if (!next?.length) return prev;
  const out = [...(prev ?? [])];
  const seen = new Set(out.map(item => item.url));
  for (const item of next) {
    if (item?.url && !seen.has(item.url)) {
      seen.add(item.url);
      out.push(item);
    }
  }
  return out.length ? out : undefined;
}

let clientKeySeq = 0;
function nextClientKey(prefix: string): string {
  return `${prefix}_${++clientKeySeq}_${Date.now().toString(36)}`;
}
function withClientKey(m: Message, prefix = 'msg'): Message {
  if (m.clientKey) return m;
  return { ...m, clientKey: typeof m.id === 'number' ? `hist_${m.id}` : nextClientKey(prefix) };
}

export const empty: Chat = { messages: [], busy: false, status: 'Ready', hasOlder: false };

/** Prepend an older page of history from Gateway SQLite without duplicating or losing live messages. */
export function prependHistory(c: Chat, older: Message[], hasOlder: boolean): Chat {
  if (!older.length) return { ...c, hasOlder };
  const existingIds = new Set(c.messages.map(m => m.id).filter((id): id is number => typeof id === 'number'));
  const existingKeys = new Set(c.messages.map(m => m.clientKey).filter((k): k is string => Boolean(k)));
  const fresh = older
    .filter(m => (typeof m.id !== 'number' || !existingIds.has(m.id)) && (!m.clientKey || !existingKeys.has(m.clientKey)))
    .map(m => withClientKey(m, 'hist'));
  if (!fresh.length) return { ...c, hasOlder };
  return { ...c, messages: [...fresh, ...c.messages], hasOlder };
}

const last = (c: Chat) => c.messages[c.messages.length - 1];
function lastForeground(c: Chat): Message | undefined {
  for (let i = c.messages.length - 1; i >= 0; i--) {
    if (!c.messages[i].background) return c.messages[i];
  }
}
const show = (data: unknown) => data === undefined || data === null ? undefined : typeof data === 'string' ? data : JSON.stringify(data);

/** The reply being written: the open assistant message, or a new one. */
function reply(c: Chat): [Chat, Message] {
  const m = lastForeground(c);
  if (m?.role === 'assistant' && m.open) return [c, m];
  const fresh: Message = { clientKey: nextClientKey('asst'), role: 'assistant', text: '', tools: [], open: true };
  return [{ ...c, messages: [...c.messages, fresh] }, fresh];
}

function change(c: Chat, m: Message, to: Partial<Message>): Chat {
  return { ...c, messages: c.messages.map(x => (x === m ? { ...m, ...to } : x)) };
}

/** The person typed a message and it was sent. */
export function sent(c: Chat, text: string, pics?: string[]): Chat {
  const m: Message = { clientKey: nextClientKey('cli'), role: 'user', text, tools: [], open: false, ...(pics?.length ? { pics } : {}) };
  return { messages: [...c.messages, m], busy: true, status: 'Thinking' };
}

export function onEvent(c: Chat, e: AgentEvent): Chat {
  const text = (e.text ?? '').trim();
  switch (e.event) {
    case 'user': {   // the microphone heard them; a typed line comes back as the same words, already shown
      const m = lastForeground(c);
      if (m?.role === 'user' && m.text === text && (!m.id || !e.messageId || m.id === e.messageId)) {
        const patch: Partial<Message> = {};
        if (e.messageId) patch.id = e.messageId;
        if (!m.pics?.length && e.pics?.length) patch.pics = e.pics;
        return Object.keys(patch).length ? change({ ...c, busy: true }, m, patch) : { ...c, busy: true };
      }
      const next = { ...sent(c, text, e.pics?.length ? e.pics : undefined), status: c.status };
      return e.messageId ? change(next, last(next), {id: e.messageId}) : next;
    }
    case 'delta': {   // raw streamed text: appended exactly as it comes
      const d = e.text ?? '';
      if (!d) return c;
      const [n, m] = reply(c);
      return m.whole ? n : change({ ...n, status: 'Responding' }, m, { text: m.text + d });
    }
    case 'history': {
      const existingById = new Map<number, string>();
      for (const prev of c.messages) {
        if (typeof prev.id === 'number' && prev.clientKey) existingById.set(prev.id, prev.clientKey);
      }
      const nextMessages = (e.messages ?? []).map(m => {
        const preservedKey = typeof m.id === 'number' ? existingById.get(m.id) : undefined;
        return preservedKey ? { ...m, clientKey: preservedKey } : withClientKey(m, 'hist');
      });
      return { ...empty, messages: nextMessages, hasOlder: Boolean(e.hasOlder) };
    }
    case 'scheduled_result': {
      if (typeof e.messageId !== 'number' || !text || c.messages.some(m => m.id === e.messageId)) return c;
      return { ...c, messages: [...c.messages, {
        id: e.messageId, clientKey: `hist_${e.messageId}`, role: 'assistant', text, tools: [], open: false, background: true,
      }] };
    }
    case 'reset':
      // Compatibility with older Nexus servers. They emitted reset whenever
      // EventSource reconnected, including after a phone resumed from the
      // background. A transport reconnect must never erase the visible log;
      // the following history event replaces it authoritatively.
      return c;
    case 'audio': {
      if (!text) return c;
      const [n, m] = reply(c);
      if (m.whole) return n;   // Omni sends the whole reply first, then its sentences as they are voiced
      return change(n, m, { text: m.text ? `${m.text} ${text}` : text });
    }
    case 'assistant': {
      if (!text && !e.media?.length && !e.visuals?.length) return c;
      const [n, m] = reply(c);
      const merged = mergeMedia(m.media, e.media);
      const mergedVisuals = mergeVisuals(m.visuals, e.visuals);
      return change(n, m, {
        ...(text ? { text, whole: true } : {}),
        ...(merged ? { media: merged } : {}),
        ...(mergedVisuals ? { visuals: mergedVisuals } : {}),
      });
    }
    case 'media': {
      if (!e.media?.length) return c;
      const [n, m] = reply(c);
      const merged = mergeMedia(m.media, e.media);
      return merged ? change(n, m, { media: merged }) : n;
    }
    case 'visual': {
      if (!e.visuals?.length) return c;
      const [n, m] = reply(c);
      const mergedVisuals = mergeVisuals(m.visuals, e.visuals);
      return mergedVisuals ? change(n, m, { visuals: mergedVisuals }) : n;
    }
    case 'thinking': {
      if (!e.text) return c;
      const [n, m] = reply(c);
      const tools = [...m.tools];
      const previous = tools[tools.length - 1];
      if (previous?.thinking && n.status === 'Thinking')
        tools[tools.length - 1] = { ...previous, detail: (previous.detail ?? '') + e.text };
      else tools.push({ name: 'Thinking', thinking: true, detail: e.text });
      return change({ ...n, status: 'Thinking' }, m, { tools });
    }
    case 'tool': {
      const [n, m] = reply(c);
      const tools = [...m.tools];
      const index = e.callId ? tools.findIndex(t => t.callId === e.callId) : -1;
      const isNewRun = index < 0 && (!e.phase || e.phase === 'running');
      let nextText = m.text;
      // When a new tool call starts after pre-tool narration, fold that intermediate narration
      // into the activity timeline so multi-step loops never glue narrations into one giant block.
      if (isNewRun && !m.whole && m.text.trim()) {
        tools.push({ name: 'Update', thinking: true, note: true, detail: m.text.trim() });
        nextText = '';
      }
      const item: Tool = { ...(index >= 0 ? tools[index] : {}), name: text || 'tool',
        callId: e.callId, phase: e.phase };
      if (!e.phase || e.phase === 'running') item.detail = show(e.data);
      else { item.result = show(e.data); item.durationMs = e.durationMs; }
      if (e.phase === 'completed' && e.fileChange) item.fileChange = e.fileChange;
      if (index < 0) tools.push(item);
      else tools[index] = item;
      return change(
        { ...n, status: tools.some(t => t.phase === 'running') ? 'Using tools' : 'Working' },
        m,
        nextText === m.text ? { tools } : { tools, text: nextText },
      );
    }
    case 'feeling': {
      const [n, m] = reply(c);
      const tool = { name: 'feeling', detail: text };
      return change(n, m, { tools: [...m.tools, tool] });
    }
    case 'state':
      return text ? { ...c, status: text } : c;
    case 'status':
      return text.startsWith('error') ? { ...c, messages: [...c.messages, { clientKey: nextClientKey('note'), role: 'note', text, tools: [], open: false }] } : c;
    case 'done': {
      const messages = c.messages
        .filter(m => !(m.role === 'assistant' && m.open && !m.text && !m.tools.length && !m.media?.length && !m.visuals?.length))
        .map(m => (m.open ? { ...m, open: false, tools: m.tools.map(t =>
          t.phase === 'running' ? { ...t, phase: 'unconfirmed' as const } : t) } : m));
      return { messages, busy: false, status: 'Ready' };
    }
    default:
      return c;
  }
}
