// Pure helpers for P2-1: context meter estimation, manual compaction summaries, and rewindable turn selection.
import type { SessionCompressResult, SessionRewindResult } from '../gateway/index.ts';
import type { ChatRow, ReplyDraft } from './state.ts';

export const DEFAULT_CONTEXT_WINDOW = 128_000;

export type ContextLevel = 'ok' | 'warn' | 'high';

export type ContextUsageEstimate = {
  usedTokens: number;
  windowTokens: number;
  knownWindow: boolean;
  percent: number;
  level: ContextLevel;
  messageCount: number;
  label: string;
  detail: string;
};

export type RewindableTurn = {
  messageId: number;
  role: 'user' | 'assistant';
  preview: string;
  createdAt: number;
};

export function formatTokenCount(tokens: number): string {
  const n = Math.max(0, Math.round(Number.isFinite(tokens) ? tokens : 0));
  if (n >= 1_000_000) return `${(n / 1_000_000).toFixed(1)}M`;
  if (n >= 10_000) return `${Math.round(n / 1000)}k`;
  if (n >= 1_000) return `${(n / 1000).toFixed(1)}k`;
  return String(n);
}

function charsToTokens(chars: number): number {
  return chars <= 0 ? 0 : Math.ceil(chars / 4);
}

/** Estimate tokens currently in the visible conversation transcript + any in-flight reply draft. */
export function estimateContextUsage(
  rows: readonly ChatRow[],
  pending: ReplyDraft | null,
  modelContextTokens?: number,
): ContextUsageEstimate {
  let chars = 0;
  let messageCount = 0;

  for (const row of rows) {
    if (row.kind === 'message') {
      messageCount += 1;
      chars += row.content.length + (row.thinking?.length ?? 0) + 16;
    } else if (row.kind === 'reply') {
      messageCount += 1;
      chars += row.answer.length + row.reasoning.length + 16;
      for (const tool of row.tools) {
        chars += tool.tool.length + (tool.output?.length ?? 0) + (tool.error?.length ?? 0) + 24;
      }
    }
  }

  if (pending) {
    chars += pending.answer.length + pending.reasoning.length + 16;
    for (const tool of pending.tools) {
      chars += tool.tool.length + (tool.output?.length ?? 0) + (tool.error?.length ?? 0) + 24;
    }
  }

  const usedTokens = charsToTokens(chars);
  const knownWindow = typeof modelContextTokens === 'number' && Number.isFinite(modelContextTokens) && modelContextTokens > 0;
  const windowTokens = knownWindow ? Math.round(modelContextTokens) : DEFAULT_CONTEXT_WINDOW;
  const rawPct = windowTokens > 0 ? (usedTokens / windowTokens) * 100 : 0;
  const percent = Math.max(0, Math.min(100, Math.round(rawPct)));
  const level: ContextLevel = percent >= 85 ? 'high' : percent >= 65 ? 'warn' : 'ok';
  const label = `Ctx ${percent}%`;
  const windowSuffix = knownWindow ? '' : ' default';
  const detail = `~${formatTokenCount(usedTokens)} / ${formatTokenCount(windowTokens)} tokens (${percent}% est.${windowSuffix})`;

  return { usedTokens, windowTokens, knownWindow, percent, level, messageCount, label, detail };
}

/** Extract server-persisted history turns with numeric IDs that /v1/sessions/{id}/rewind can trim after. */
export function rewindableMessages(rows: readonly ChatRow[]): RewindableTurn[] {
  const out: RewindableTurn[] = [];
  for (const row of rows) {
    if (row.kind !== 'message') continue;
    if (!/^\d+$/.test(row.id)) continue;
    const messageId = Number(row.id);
    if (!Number.isSafeInteger(messageId) || messageId <= 0) continue;
    const cleaned = row.content.replace(/\s+/g, ' ').trim();
    const preview = cleaned.length > 96 ? cleaned.slice(0, 95) + '…' : cleaned || '(empty message)';
    out.push({ messageId, role: row.role, preview, createdAt: row.createdAt });
  }
  return out;
}

export function summarizeCompressResult(result: SessionCompressResult): string {
  if (!result.ok) return result.error || 'Could not compact session context.';
  if (!result.compacted) {
    return result.beforeMessages > 0
      ? `Nothing to compact (${result.beforeMessages} message${result.beforeMessages === 1 ? '' : 's'}).`
      : 'Nothing to compact yet.';
  }
  const before = formatTokenCount(result.beforeTokensEst);
  const after = formatTokenCount(result.afterTokensEst);
  return `Compacted ${result.beforeMessages} message${result.beforeMessages === 1 ? '' : 's'} (~${before} → ~${after} tokens).`;
}

export function summarizeRewindResult(result: SessionRewindResult): string {
  if (!result.ok) return result.error || 'Could not rewind session.';
  const parts: string[] = [];
  if (result.restoredTo) parts.push(`Restored checkpoint ${result.restoredTo}`);
  if (result.trimmedMessages > 0) {
    parts.push(`Trimmed ${result.trimmedMessages} message${result.trimmedMessages === 1 ? '' : 's'}`);
  }
  return parts.length > 0 ? parts.join(' · ') + '.' : 'Session rewound.';
}
