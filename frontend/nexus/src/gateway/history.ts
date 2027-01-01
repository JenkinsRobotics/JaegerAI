import type { HistoryMessage, HistoryToolCall } from './types.ts';
import { isRecord, stringValue as text } from './wire-values.ts';

/** `StoredMessageRecord` -> `HistoryMessage`. System and tool rows and internal bookkeeping rows are skipped. */
export function toHistoryMessage(row: unknown): HistoryMessage | null {
  if (!isRecord(row)) return null;
  const role = row.role === 'user' ? 'user' : row.role === 'assistant' ? 'assistant' : null;
  if (!role) return null;
  const metadata = isRecord(row.metadata) ? row.metadata : {};
  if (metadata.internal === true) return null;
  const presentation = Array.isArray(metadata.presentation) ? metadata.presentation : [];
  const thinking = presentation
    .filter((part) => isRecord(part) && part.type === 'thinking' && typeof part.text === 'string')
    .map((part) => text(part.text))
    .join('');
  const tools: HistoryToolCall[] = [];
  for (let i = 0; i < presentation.length; i++) {
    const part = presentation[i];
    if (!isRecord(part) || part.type !== 'tool') continue;
    const rawStatus = text(part.status).toLowerCase();
    const status: HistoryToolCall['status'] =
      rawStatus === 'failed' || rawStatus === 'error'
        ? 'error'
        : rawStatus === 'running'
          ? 'running'
          : 'complete';
    const toolName = text(part.toolName) || text(part.tool_name) || text(part.tool) || 'tool';
    const callId = text(part.callId) || text(part.call_id) || `hist_tool_${i}`;
    const entry: HistoryToolCall = { callId, tool: toolName, status };
    if (part.arguments !== undefined) entry.args = part.arguments;
    else if (part.args !== undefined) entry.args = part.args;
    else if (isRecord(part.fileChange) && typeof part.fileChange.path === 'string') {
      entry.args = { path: part.fileChange.path };
    }
    const output = text(part.output) || text(part.output_preview);
    if (output) entry.output = output;
    const err = text(part.error);
    if (err) entry.error = err;
    if (typeof part.durationMs === 'number' && Number.isFinite(part.durationMs)) entry.durationMs = part.durationMs;
    else if (typeof part.duration_ms === 'number' && Number.isFinite(part.duration_ms)) entry.durationMs = part.duration_ms;
    tools.push(entry);
  }
  const created = typeof row.created_at === 'number' ? row.created_at : 0;
  const message: HistoryMessage = {
    id: String(row.id ?? ''),
    role,
    content: text(row.content),
    createdAt: Math.round(created * 1000),
  };
  if (typeof metadata.error === 'string' && metadata.error) message.error = metadata.error;
  if (thinking) message.thinking = thinking;
  if (tools.length > 0) message.tools = tools;
  if (Object.keys(metadata).length > 0) message.metadata = metadata;
  return message;
}
