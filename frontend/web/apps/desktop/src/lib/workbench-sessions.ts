import { JAEGER_GATEWAY_PROTOCOL, type SessionHandle, type SessionSnapshotResult, type StoredMessageRecord } from './jaeger-gateway-contract.generated'
import { modelProvider } from './workbench-models'

export const running = (state?: string | null) => state === 'running' || state === 'recovering' || state === 'waiting_approval'
export const defaultProfile = 'default'

export function messageRows(messages: StoredMessageRecord[] = []) {
  return messages.filter(message => message.role !== 'tool').map(message => ({
    role: message.role,
    row_id: message.id,
    text: message.content,
    content: message.content,
    timestamp: message.created_at,
    ...(message.metadata ? { metadata: message.metadata } : {})
  }))
}

export function sessionRow(handle: SessionHandle, snapshot?: SessionSnapshotResult) {
  const messages = snapshot?.messages
  return {
    id: handle.session_id,
    title: handle.title || 'Untitled chat',
    profile: defaultProfile,
    connection_id: 'local',
    cwd: handle.workspace || '',
    model: handle.model || '',
    provider: handle.model ? modelProvider(handle.model) : '',
    git_branch: null,
    git_repo_root: null,
    archived: handle.archived ?? false,
    started_at: messages?.[0]?.created_at ?? handle.updated_at ?? 0,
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
    profile_name: defaultProfile,
    title: handle.title || 'Untitled chat',
    model: handle.model || '',
    provider: handle.model ? modelProvider(handle.model) : '',
    cwd: handle.workspace || '',
    archived: handle.archived ?? false,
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
    profile: defaultProfile,
    message_count: messages.length,
    messages,
    info: sessionInfo(snapshot.handle, snapshot.latest_seq),
    prompts: [],
    pending_submissions: snapshot.queued?.map(item => ({
      submission_id: item.input_id, admission_id: item.request_id, text: item.text, status: 'queued'
    })) ?? []
  }
}
