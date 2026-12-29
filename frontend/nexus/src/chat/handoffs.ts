// Pure model for Grok Bot-style inline bot/subagent handoff markers & live working pill in chat.
import type { SubagentRun } from '../gateway/types.ts';
import type { ChatRow, MessageRow } from './state.ts';

export type HandoffEntry = {
  id: string;
  sender: string;
  recipient: string;
  status: string;
  title: string;
  preview: string;
  content: string;
  createdAt: number;
  handoffId?: string;
  botId?: string;
  peerId?: string;
};

export type TranscriptSegment =
  | { kind: 'row'; row: ChatRow }
  | { kind: 'handoff-single'; id: string; row: MessageRow; entry: HandoffEntry }
  | {
      kind: 'handoff-group';
      id: string;
      rows: MessageRow[];
      entries: HandoffEntry[];
      messageCount: number;
      botCount: number;
      botNames: string[];
      label: string;
    };

export type WorkingSubagentItem = {
  agentId: string;
  name: string;
  role: string;
  stepLabel: string;
  elapsed: string;
  canStop: boolean;
};

export type WorkingPillSummary = {
  count: number;
  headline: string;
  detail: string;
  items: WorkingSubagentItem[];
};

const TERMINAL_SUBAGENT_STATUSES = new Set([
  'completed',
  'complete',
  'done',
  'failed',
  'error',
  'stopped',
  'cancelled',
  'canceled',
  'timeout',
  'timed_out',
  'paused',
  'blocked',
  'needs_input',
  'idle',
  'offline',
  'stalled',
]);

function str(v: unknown): string {
  return typeof v === 'string' ? v.trim() : '';
}

export function isHandoffRow(row: ChatRow): row is MessageRow {
  return row.kind === 'message' && row.classification === 'handoff';
}

export function extractHandoffEntry(row: MessageRow): HandoffEntry {
  const meta = row.metadata;
  const sender = str(meta?.caller) || str(meta?.from_agent) || str(meta?.from_bot) || str(meta?.sender) || 'Agent';
  const recipient = str(meta?.recipient) || str(meta?.to_agent) || str(meta?.to_bot) || 'Jaeger';
  const status = str(meta?.status) || 'handoff';
  const title = str(meta?.title);
  const firstLine = row.content.split(/\r?\n/).map((l) => l.trim()).find(Boolean) ?? '';
  const preview = (title || firstLine).replace(/^\*\*|\*\*$/g, '').slice(0, 140);
  return {
    id: row.id,
    sender,
    recipient,
    status,
    title,
    preview,
    content: row.content,
    createdAt: row.createdAt,
    handoffId: str(meta?.handoff_id) || undefined,
    botId: str(meta?.bot_id) || undefined,
    peerId: str(meta?.peer_id) || undefined,
  };
}

export function formatSingleHandoffLabel(entry: HandoffEntry): string {
  return 'Message from ' + entry.sender;
}

function collectBotNames(entries: readonly HandoffEntry[]): string[] {
  const seen = new Map<string, string>();
  for (const e of entries) {
    for (const candidate of [e.sender, e.recipient]) {
      const clean = candidate.trim();
      if (!clean) continue;
      const lower = clean.toLowerCase();
      if (lower === 'jaeger' || lower === 'user' || lower === 'owner') continue;
      if (!seen.has(lower)) seen.set(lower, clean);
    }
  }
  if (seen.size === 0 && entries[0]?.sender) {
    return [entries[0].sender];
  }
  return [...seen.values()];
}

export function formatGroupedHandoffLabel(messageCount: number, botNames: readonly string[]): string {
  const msgWord = messageCount === 1 ? 'message' : 'messages';
  if (botNames.length === 1) {
    return messageCount + ' ' + msgWord + ' with ' + botNames[0];
  }
  const count = Math.max(botNames.length, 2);
  return messageCount + ' ' + msgWord + ' with ' + count + ' Bots';
}

export function groupTranscriptRows(rows: readonly ChatRow[]): TranscriptSegment[] {
  const segments: TranscriptSegment[] = [];
  let i = 0;
  while (i < rows.length) {
    const current = rows[i];
    if (!isHandoffRow(current)) {
      segments.push({ kind: 'row', row: current });
      i += 1;
      continue;
    }
    const run: MessageRow[] = [current];
    let j = i + 1;
    while (j < rows.length && isHandoffRow(rows[j])) {
      run.push(rows[j] as MessageRow);
      j += 1;
    }
    const entries = run.map(extractHandoffEntry);
    if (run.length === 1) {
      segments.push({ kind: 'handoff-single', id: current.id, row: current, entry: entries[0] });
    } else {
      const botNames = collectBotNames(entries);
      segments.push({
        kind: 'handoff-group',
        id: 'handoff-group:' + run[0].id + ':' + run.length,
        rows: run,
        entries,
        messageCount: run.length,
        botCount: botNames.length,
        botNames,
        label: formatGroupedHandoffLabel(run.length, botNames),
      });
    }
    i = j;
  }
  return segments;
}

export function isSubagentActive(run: SubagentRun): boolean {
  const status = (run.status || '').trim().toLowerCase();
  if (TERMINAL_SUBAGENT_STATUSES.has(status)) return false;
  if (run.finishedAt && run.finishedAt > 0) return false;
  return ['running', 'working', 'in_progress', 'thinking', 'executing'].includes(status);
}

export function sessionWorkers(workers: readonly SubagentRun[], id: string | null) {
  return workers.filter(w => !!id && (w.originSession === id || w.directSession === id));
}

export function workerKeys(workers: readonly SubagentRun[]) {
  const keys = new Set<string>();
  for (const w of workers) {
    if (!isSubagentActive(w)) continue;
    const role = (w.role || '').trim().toLowerCase();
    const owner = String((w as { ownerAgent?: string; owner_agent?: string }).ownerAgent ?? (w as { owner_agent?: string }).owner_agent ?? '').trim().toLowerCase();
    if (owner) keys.add(owner);
    if (role) keys.add(role);
    // Only include agentId when it is NOT an ephemeral sub_* worker run ID (or when no permanent role/owner exists).
    const aid = (w.agentId || '').trim().toLowerCase();
    if (aid && (!aid.startsWith('sub_') || (!role && !owner))) {
      keys.add(aid);
    }
  }
  return keys;
}

export function selectActiveSubagents(runs: readonly SubagentRun[]): SubagentRun[] {
  return runs.filter(isSubagentActive);
}

export function formatElapsed(startedAt: number | null | undefined, nowMs: number = Date.now()): string {
  if (typeof startedAt !== 'number' || !Number.isFinite(startedAt) || startedAt <= 0) return '';
  // Normalize Unix seconds (< 1e12) vs milliseconds.
  const startMs = startedAt < 1e12 ? startedAt * 1000 : startedAt;
  const diffSec = Math.max(0, Math.floor((nowMs - startMs) / 1000));
  if (diffSec < 60) return diffSec + 's';
  const mins = Math.floor(diffSec / 60);
  const secs = diffSec % 60;
  if (mins < 60) return mins + 'm ' + secs + 's';
  const hrs = Math.floor(mins / 60);
  return hrs + 'h ' + (mins % 60) + 'm';
}

function latestStepLabel(run: SubagentRun): string {
  const last = run.progress.length > 0 ? run.progress[run.progress.length - 1] : null;
  if (last?.event?.trim()) {
    const label = last.tool?.trim() ? last.event.trim() + ': ' + last.tool.trim() : last.event.trim();
    return label.slice(0, 80);
  }
  if (run.steps > 0) return 'Step ' + run.steps;
  return run.status || 'working';
}

export function summarizeWorkingPill(active: readonly SubagentRun[], nowMs: number = Date.now()): WorkingPillSummary | null {
  if (active.length === 0) return null;
  const items: WorkingSubagentItem[] = active.map((run) => ({
    agentId: run.agentId,
    name: run.role && run.role !== 'worker' ? run.role[0].toUpperCase() + run.role.slice(1) : run.title || run.agentId,
    role: run.role || 'subagent',
    stepLabel: latestStepLabel(run),
    elapsed: formatElapsed(run.startedAt, nowMs),
    canStop: run.canStop !== false,
  }));
  if (items.length === 1) {
    const one = items[0];
    return {
      count: 1,
      headline: one.name + ' is working',
      detail: one.elapsed ? one.stepLabel + ' · ' + one.elapsed : one.stepLabel,
      items,
    };
  }
  const owners = new Map<string, string>();
  for (const run of active) {
    const role = run.role.trim();
    const key = role && role !== 'worker' ? role.toLowerCase() : run.agentId;
    owners.set(key, role && role !== 'worker' ? role[0].toUpperCase() + role.slice(1) : run.title || key);
  }
  const names = [...owners.values()].slice(0, 2).join(', ');
  const extra = owners.size > 2 ? ' +' + (owners.size - 2) : '';
  return {
    count: items.length,
    headline: items.length + ' tasks running',
    detail: names + extra,
    items,
  };
}
