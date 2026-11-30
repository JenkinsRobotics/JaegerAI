// The chat's record of a conversation, built from the agent's events. Copied from Omni's screen; Jaeger AI's server
// (gateway.py) sends: user (a run started, typed here or anywhere else), delta (reply text as the Gateway streams it),
// assistant (the whole reply), tool, state, status, done, reset (a new chat). Omni's audio/feeling still work.
// Pure functions, so the screen and its tests share them.

type Phase = 'running' | 'completed' | 'failed' | 'unconfirmed';
export type FileChange = { path: string; added: number; removed: number; diff: string; truncated: boolean };
export type Tool = { name: string; detail?: string; callId?: string; phase?: Phase; result?: string; durationMs?: number; thinking?: boolean; fileChange?: FileChange };
export type Message = { id?: number; role: 'user' | 'assistant' | 'note'; text: string; tools: Tool[]; open: boolean; whole?: boolean; pics?: string[] };   // pics: pictures the person sent (data URLs)
export type Chat = { messages: Message[]; busy: boolean; status: string; hasOlder?: boolean };
export type AgentEvent = { messages?: Message[]; hasOlder?: boolean; event?: string; text?: string; data?: unknown; callId?: string; phase?: Phase; durationMs?: number; fileChange?: FileChange; messageId?: number; pics?: string[] };

export const empty: Chat = { messages: [], busy: false, status: 'Ready', hasOlder: false };

/** Prepend an older page of history from Gateway SQLite without duplicating or losing live messages. */
export function prependHistory(c: Chat, older: Message[], hasOlder: boolean): Chat {
  if (!older.length) return { ...c, hasOlder };
  const existingIds = new Set(c.messages.map(m => m.id).filter((id): id is number => typeof id === 'number'));
  const fresh = older.filter(m => typeof m.id !== 'number' || !existingIds.has(m.id));
  if (!fresh.length) return { ...c, hasOlder };
  return { ...c, messages: [...fresh, ...c.messages], hasOlder };
}

const last = (c: Chat) => c.messages[c.messages.length - 1];
const show = (data: unknown) => data === undefined || data === null ? undefined : typeof data === 'string' ? data : JSON.stringify(data);

/** The reply being written: the open assistant message, or a new one. */
function reply(c: Chat): [Chat, Message] {
  const m = last(c);
  if (m?.role === 'assistant' && m.open) return [c, m];
  const fresh: Message = { role: 'assistant', text: '', tools: [], open: true };
  return [{ ...c, messages: [...c.messages, fresh] }, fresh];
}

function change(c: Chat, m: Message, to: Partial<Message>): Chat {
  return { ...c, messages: c.messages.map(x => (x === m ? { ...m, ...to } : x)) };
}

/** The person typed a message and it was sent. */
export function sent(c: Chat, text: string, pics?: string[]): Chat {
  const m: Message = { role: 'user', text, tools: [], open: false, ...(pics?.length ? { pics } : {}) };
  return { messages: [...c.messages, m], busy: true, status: 'Thinking' };
}

export function onEvent(c: Chat, e: AgentEvent): Chat {
  const text = (e.text ?? '').trim();
  switch (e.event) {
    case 'user': {   // the microphone heard them; a typed line comes back as the same words, already shown
      const m = last(c);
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
    case 'history':
      return { ...empty, messages: e.messages ?? [], hasOlder: Boolean(e.hasOlder) };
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
      if (!text) return c;
      const [n, m] = reply(c);
      return change(n, m, { text, whole: true });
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
      const item: Tool = { ...(index >= 0 ? tools[index] : {}), name: text || 'tool',
        callId: e.callId, phase: e.phase };
      if (!e.phase || e.phase === 'running') item.detail = show(e.data);
      else { item.result = show(e.data); item.durationMs = e.durationMs; }
      if (e.phase === 'completed' && e.fileChange) item.fileChange = e.fileChange;
      if (index < 0) tools.push(item);
      else tools[index] = item;
      return change({ ...n, status: tools.some(t => t.phase === 'running') ? 'Using tools' : 'Working' }, m, { tools });
    }
    case 'feeling': {
      const [n, m] = reply(c);
      const tool = { name: 'feeling', detail: text };
      return change(n, m, { tools: [...m.tools, tool] });
    }
    case 'state':
      return text ? { ...c, status: text } : c;
    case 'status':
      return text.startsWith('error') ? { ...c, messages: [...c.messages, { role: 'note', text, tools: [], open: false }] } : c;
    case 'done': {
      const messages = c.messages
        .filter(m => !(m.role === 'assistant' && m.open && !m.text && !m.tools.length))
        .map(m => (m.open ? { ...m, open: false, tools: m.tools.map(t =>
          t.phase === 'running' ? { ...t, phase: 'unconfirmed' as const } : t) } : m));
      return { messages, busy: false, status: 'Ready' };
    }
    default:
      return c;
  }
}
