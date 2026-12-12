import type { ChatMessagePart } from './chat-messages/types'
import { JAEGER_GATEWAY_PROTOCOL, type SessionHandle, type SessionSnapshotResult, type StoredMessageRecord } from './jaeger-gateway-contract.generated'
import { modelProvider } from './workbench-models'
import { unfinishedVerdicts } from './workbench-transcript'

export const running = (state?: string | null) => state === 'running' || state === 'recovering' || state === 'waiting_approval'
export const defaultProfile = 'default'

// Only use the Gateway's redacted display previews. The underlying model/tool
// records can contain sensitive data and do not belong in the transcript.
export function toolPreview(ok: unknown, output: unknown, error: unknown) {
  const failure = typeof error === 'string' ? error.slice(0, 1000) : ''
  if (ok === false || failure) return { error: failure || true, result: { error: failure || 'Tool failed.' } }
  if (ok === true && typeof output === 'string') return { result: output.slice(0, 1000) }
  return {}
}

// Keep the original assistant row, cursor and final reply. A stored card
// has no arguments, so do not reconstruct them from text or file changes.
export function storedWorkbenchTools(message: { role: string; timestamp?: number }): ChatMessagePart[] {
  if (message.role !== 'assistant' || !('jaegerTools' in message) || !Array.isArray(message.jaegerTools)) return []
  const seen = new Set<string>()
  const tools: ChatMessagePart[] = []
  for (const card of message.jaegerTools) {
    if (card?.type !== 'tool' || typeof card.callId !== 'string' || !card.callId || seen.has(card.callId) ||
      typeof card.toolName !== 'string' || !card.toolName) continue
    seen.add(card.callId)
    const ok = card.status === 'completed' ? true : card.status === 'failed' ? false : undefined
    const preview = toolPreview(ok, card.output, card.error)
    tools.push({
      type: 'tool-call', toolCallId: card.callId, toolName: card.toolName,
      args: {}, argsText: '', completedAt: message.timestamp ?? 0, isError: Boolean(preview.error),
      ...(preview.result === undefined ? {} : { result: preview.result })
    })
  }
  return tools
}

export function messageRows(messages: StoredMessageRecord[] = []) {
  return messages.filter(message => message.role !== 'tool').map(message => ({
    role: message.role,
    row_id: message.id,
    text: message.content,
    content: message.content,
    timestamp: message.created_at,
    ...(message.role === 'assistant' && Array.isArray(message.metadata?.presentation)
      ? { jaegerTools: message.metadata.presentation.filter(card => card?.type === 'tool') } : {}),
    ...(message.role === 'assistant' && unfinishedVerdicts.has(String(message.metadata?.verdict))
      ? { display_metadata: JSON.stringify({ interrupted: true }) } : {}),
    ...(message.metadata ? { metadata: message.metadata } : {})
  }))
}

export function sessionRow(handle: SessionHandle, snapshot?: SessionSnapshotResult) {
  const messages = snapshot?.messages
  return {
    id: handle.session_id,
    title: handle.title || 'Untitled chat',
    profile: handle.agent_id || defaultProfile,
    connection_id: 'local',
    cwd: handle.workspace || '',
    model: handle.model || '',
    provider: handle.model ? modelProvider(handle.model) : '',
    git_branch: null,
    git_repo_root: null,
    archived: handle.archived ?? false,
    pinned: handle.pinned ?? false,
    unread: handle.unread ?? false,
    started_at: handle.created_at ?? messages?.[0]?.created_at ?? handle.updated_at ?? 0,
    updated_at: handle.updated_at ?? 0,
    ended_at: null,
    message_count: messages?.length ?? handle.message_count ?? 0,
    preview: messages?.at(-1)?.content.slice(0, 120) ?? '',
    source: 'gui',
    running: running(handle.execution_state)
  }
}

export function sessionInfo(handle: SessionHandle, seq: number) {
  return {
    session_id: handle.session_id,
    stored_session_id: handle.session_id,
    profile_name: handle.agent_id || defaultProfile,
    title: handle.title || 'Untitled chat',
    model: handle.model || '',
    provider: handle.model ? modelProvider(handle.model) : '',
    cwd: handle.workspace || '',
    archived: handle.archived ?? false,
    pinned: handle.pinned ?? false,
    unread: handle.unread ?? false,
    revision: handle.revision,
    execution_generation: handle.execution_generation,
    replay_epoch: String(handle.authority_epoch),
    last_sequence: seq,
    running: running(handle.execution_state),
    desktop_contract: 8,
    desktop_protocol: JAEGER_GATEWAY_PROTOCOL
  }
}

export function sessionSnapshot(snapshot: SessionSnapshotResult) {
  const messages = messageRows(snapshot.messages)
  return {
    ...sessionInfo(snapshot.handle, snapshot.latest_seq),
    profile: snapshot.handle.agent_id || defaultProfile,
    message_count: messages.length,
    messages,
    info: sessionInfo(snapshot.handle, snapshot.latest_seq),
    prompts: [],
    pending_submissions: snapshot.queued?.map(item => ({
      submission_id: item.input_id, admission_id: item.request_id, text: item.text, status: 'queued'
    })) ?? []
  }
}
