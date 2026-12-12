import { readOfflineOnly } from './workbench-preferences'
import { WorkbenchUploads } from './workbench-uploads'
import { guardLocalTranscript, unfinishedVerdicts } from './workbench-transcript'
import { approvalConfig } from './workbench-approvals'
import { JaegerGatewayChat, type ChatGatewayEvent } from './jaeger-gateway-chat'
import type { PendingPromptEntry, SessionHandle, SessionSnapshotResult } from './jaeger-gateway-contract.generated'
import { type Fields, type GatewayApi, stringField, unsupported, WorkbenchRequestError } from './workbench-backend'
import { guardLeadModel, modelOptions, modelProvider } from './workbench-models'
import { workerRoster, type RosterScope } from './workbench-roster'
import { defaultProfile, sessionInfo, sessionRow, sessionSnapshot, toolPreview } from './workbench-sessions'

export class WorkbenchChat {
  readonly gateway: JaegerGatewayChat
  readonly sessions = new Map<string, SessionHandle>()
  private readonly scheduledRows = new Map<string, Set<number>>()
  private readonly prompts = new Map<string, PendingPromptEntry>()
  private readonly turns = new Map<string, { request: string; length: number; reasoningLength: number }>()
  private readonly submissions = new Map<string, string>()
  readonly uploads = new WorkbenchUploads()

  constructor(
    WebSocketType: typeof WebSocket,
    private readonly api: GatewayApi,
    private readonly deliver: (frame: Fields) => void,
    onDisconnect: () => void
  ) {
    this.gateway = new JaegerGatewayChat(WebSocketType, event => this.onEvent(event), () => {
      this.turns.clear()
      this.prompts.clear()
      this.scheduledRows.clear()
      onDisconnect()
    })
  }

  async list(includeArchived = false, search?: string) {
    const rows = new Map<string, ReturnType<typeof sessionRow>>()
    let offset = 0
    while (true) {
      const page = await this.gateway.request('session.list', { include_archived: includeArchived, limit: 300, offset, search })
      for (const handle of page.sessions ?? []) {
        this.remember(handle)
        rows.set(handle.session_id, sessionRow(handle))
      }
      if (page.next_offset == null) return [...rows.values()]
      if (page.next_offset <= offset) throw new WorkbenchRequestError('History pagination stalled.', 502)
      offset = page.next_offset
    }
  }

  async snapshot(sid: string): Promise<SessionSnapshotResult> {
    const response = await this.gateway.request('session.resume', { session_id: sid })
    this.remember(response.handle)
    for (const row of response.messages ?? []) {
      if (row.metadata?.job_id && row.metadata.background_session_id) this.rememberScheduled(sid, row.id)
    }
    return response
  }

  private rememberScheduled(sid: string, id: number): boolean {
    const rows = this.scheduledRows.get(sid) ?? new Set<number>()
    if (rows.has(id)) return false
    rows.add(id)
    if (rows.size > 500) rows.delete(rows.values().next().value!)
    this.scheduledRows.set(sid, rows)
    return true
  }

  private remember(handle: SessionHandle) {
    const current = this.sessions.get(handle.session_id)
    if (!current || current.revision <= handle.revision) this.sessions.set(handle.session_id, handle)
  }

  private emit(type: string, payload: Fields, handle: SessionHandle, admissionId?: string) {
    this.deliver({ jsonrpc: '2.0', method: 'event', params: {
      type, payload, session_id: handle.session_id, profile: handle.agent_id || defaultProfile,
      execution_generation: handle.execution_generation, replay_epoch: String(handle.authority_epoch),
      authority_epoch: handle.authority_epoch,
      ...(admissionId ? { admission_id: admissionId } : {})
    } })
  }

  private showPrompt(prompt: PendingPromptEntry, replayed = false) {
    if (this.prompts.has(prompt.prompt_id)) return
    this.prompts.set(prompt.prompt_id, prompt)
    const params = prompt.approval ? {
      request_id: prompt.prompt_id,
      session_id: prompt.session_id,
      command: prompt.approval.command || '',
      description: prompt.approval.summary,
      choices: ['once', 'deny'],
      allow_permanent: false,
      replayed
    } : { ...prompt.clarify, session_id: prompt.session_id, replayed }
    this.deliver({ jsonrpc: '2.0', id: `workbench:${prompt.prompt_id}`, method: prompt.kind, params })
  }

  async respond(promptId: string, result: Fields) {
    const prompt = this.prompts.get(promptId)
    if (!prompt) throw new Error('That request is no longer open. Reopen the chat to refresh it.')
    const choice = stringField(result.choice ?? result.decision)
    const selected = Array.isArray(result.selected_ids) ? result.selected_ids.filter(item => typeof item === 'string') : []
    const approvalDecision = ['always', 'allow_always'].includes(choice ?? '') ? 'allow_always'
      : ['session', 'allow_session'].includes(choice ?? '') ? 'allow_session'
      : ['yes', 'once', 'allow', 'approve'].includes(choice ?? '') ? 'approve'
      : 'deny'
    const payload = prompt.kind === 'approval'
      ? { decision: approvalDecision, note: stringField(result.reason) }
      : { selected_ids: selected, freeform_text: stringField(result.freeform_text ?? result.answer ?? result.value) }
    const response = await this.gateway.request('request.respond', {
      prompt_id: prompt.prompt_id, session_id: prompt.session_id,
      execution_generation: prompt.execution_generation, payload
    })
    if (!response.ok) throw new Error('The Gateway did not accept this response. Reopen the chat to refresh the request.')
    this.prompts.delete(promptId)
    return response
  }

  private onEvent(event: ChatGatewayEvent) {
    if (event.event === 'request.open') {
      this.showPrompt(event.payload.prompt)
      return
    }
    if (event.event === 'request.cancel') {
      const prompt = this.prompts.get(event.payload.prompt_id)
      this.prompts.delete(event.payload.prompt_id)
      const cancelHandle = (event.session_id ? this.sessions.get(event.session_id) : undefined)
        ?? (prompt ? this.sessions.get(prompt.session_id) : undefined)
      if (cancelHandle) {
        this.emit('request.cancel', {
          id: `workbench:${event.payload.prompt_id}`,
          method: prompt?.kind ?? 'approval',
          reason: event.payload.reason ?? 'resolved'
        }, cancelHandle)
      }
      return
    }
    const handle = event.session_id ? this.sessions.get(event.session_id) : undefined
    if (!handle) return
    if (event.event === 'scheduled.result') {
      // An independent, committed receipt cannot advance or settle the foreground turn.
      const { session_id, message_id } = event.payload
      if (session_id !== handle.session_id || event.authority_epoch !== handle.authority_epoch) return
      if (Number.isSafeInteger(message_id) && message_id > 0 && this.rememberScheduled(session_id, message_id)) {
        this.emit('scheduled.result', { ...event.payload }, handle)
      }
      return
    }
    if ((event.execution_generation ?? 0) < handle.execution_generation) return
    if (event.execution_generation != null) handle.execution_generation = event.execution_generation
    const requestId = 'request_id' in event.payload ? stringField(event.payload.request_id) : undefined
    const relay = (type: string, payload: Fields) => this.emit(type, payload, handle, requestId)
    switch (event.event) {
      case 'session.updated':
        // A mutation result and its subscription echo can arrive in either order.
        if (event.payload.revision <= handle.revision) break
        handle.title = event.payload.title ?? handle.title
        handle.revision = event.payload.revision
        if (event.payload.model !== undefined) handle.model = event.payload.model
        if (event.payload.workspace !== undefined) handle.workspace = event.payload.workspace
        handle.archived = event.payload.archived ?? handle.archived
        handle.pinned = event.payload.pinned ?? handle.pinned
        handle.unread = event.payload.unread ?? handle.unread
        handle.execution_state = event.payload.execution_state ?? handle.execution_state
        relay('session.title_updated', { session_id: handle.session_id, title: handle.title })
        relay('session.updated', { ...sessionRow(handle), session_id: handle.session_id, revision: handle.revision })
        break
      case 'turn.recovery_wait':
        handle.execution_state = 'recovering'
        relay('status.update', { ...event.payload, kind: 'recovery_wait',
          text: event.payload.notice || `Retrying in ${event.payload.wait_seconds} seconds.` })
        break
      case 'turn.state':
        handle.execution_state = event.payload.state
        relay('session.info', sessionInfo(handle, event.seq ?? 0))
        break
      case 'message.delta': {
        const request = event.payload.request_id
        const existing = this.turns.get(handle.session_id)
        const turn = existing?.request === request ? existing : { request, length: 0, reasoningLength: 0 }
        if (existing !== turn) relay('message.start', { turn_id: request, admission_id: request })
        const reasoning = event.payload.channel === 'reasoning'
        const offset = reasoning ? turn.reasoningLength : turn.length
        if (reasoning) turn.reasoningLength += event.payload.delta.length
        else turn.length += event.payload.delta.length
        this.turns.set(handle.session_id, turn)
        relay(reasoning ? 'reasoning.delta' : 'message.delta', { text: event.payload.delta, turn_id: request, segment: 0, offset })
        break
      }
      case 'message.complete': {
        this.turns.delete(handle.session_id)
        handle.execution_state = 'idle'
        const { content, error, request_id, message_id, verdict } = event.payload
        const complete = !error && !unfinishedVerdicts.has(verdict ?? '')
        const submissionId = this.submissions.get(request_id)
        this.submissions.delete(request_id)
        relay('message.complete', {
          text: content || error || '', error, turn_id: request_id, admission_id: request_id,
          status: complete ? 'complete' : 'interrupted',
          persisted_turn: { row_ids: message_id == null ? [] : [message_id], final_assistant_row_id: message_id,
            complete, submission_id: submissionId }
        })
        relay('session.info', sessionInfo(handle, event.seq ?? 0))
        break
      }
      case 'tool.start':
      case 'tool.complete': {
        const { tool_name, call_id } = event.payload
        const identity = { name: tool_name, tool: tool_name, tool_call_id: call_id }
        if (event.event === 'tool.start') relay(event.event, { ...event.payload, ...identity })
        else {
          const { ok, output_preview, error } = event.payload
          relay(event.event, { ...event.payload, ...identity, output: output_preview, ...toolPreview(ok, output_preview, error) })
        }
        break
      }
    }
  }

  async rpc(method: string, params: Fields, socketProfile?: string | null, scope?: RosterScope): Promise<unknown> {
    guardLocalTranscript(method, params)
    const sid = stringField(params.session_id) || ''
    const handle = this.sessions.get(sid)
    switch (method) {
      case 'gateway.ping': return this.gateway.request('runtime.describe', {}).then(() => ({ ok: true, pong: true }))
      case 'client.capabilities': return { ok: true, clarify_batch: true }
      case 'client.declare_device': return { ok: true }
      case 'client.hello': {
        const runtime = await this.gateway.request('runtime.describe', {})
        return { ok: true, replay_epoch: String(runtime.authority_epoch), per_session_replay: [], session_authority: true }
      }
      case 'session.list': return { sessions: await this.list(params.include_archived === true) }
      case 'subagent.roster': {
        const profile = socketProfile || defaultProfile
        if (!scope || (params.profile !== undefined && params.profile !== profile)) return { sessions: [] }
        return workerRoster(this.api, this.sessions, profile, scope)
      }
      case 'session.create': {
        const profile = stringField(params.profile)?.trim()
        // A fresh specialist tab can omit cwd. Freeze the Gateway's project at
        // creation so the next restart cannot silently move this conversation.
        const workspace = stringField(params.cwd ?? params.workspace) ||
          (await this.api<{ workspace?: string }>('/health')).workspace
        const snapshot = await this.gateway.request('session.create', {
          ...(profile && profile !== defaultProfile ? { agent_id: profile } : {}),
          model: stringField(params.model) || undefined,
          source: 'web', request_id: stringField(params.request_id), title: stringField(params.title),
          workspace
        })
        this.remember(snapshot.handle)
        this.emit('session.created', sessionRow(snapshot.handle, snapshot), snapshot.handle)
        return sessionSnapshot(snapshot)
      }
      case 'session.activate':
      case 'session.resume': {
        const snapshot = await this.snapshot(sid)
        for (const prompt of snapshot.open_requests ?? []) window.setTimeout(() => this.showPrompt(prompt, true), 0)
        return sessionSnapshot(snapshot)
      }
      case 'session.events.since': {
        const snapshot = await this.gateway.request('session.resume', { session_id: sid, include_messages: false })
        this.remember(snapshot.handle)
        const cursor = Number(params.after_seq ?? params.after ?? 0)
        return { events: [], latest_seq: snapshot.latest_seq, replay_epoch: String(snapshot.handle.authority_epoch),
          truncated: cursor < snapshot.latest_seq, snapshot_required: cursor < snapshot.latest_seq }
      }
      case 'session.cwd.set': {
        const cwd = stringField(params.cwd)
        if (!sid || !cwd) throw new WorkbenchRequestError('Select a conversation and project folder.', 400)
        return this.rpc('session.mutate', { session_id: sid, expected_revision: handle?.revision, payload: { cwd } })
      }
      case 'session.mutate': {
        const patch = (params.payload || params.patch || params) as Fields
        const result = await this.gateway.request('session.mutate', {
          session_id: sid, expected_revision: typeof params.expected_revision === 'number' ? params.expected_revision : undefined,
          expected_generation: typeof params.expected_generation === 'number' ? params.expected_generation : undefined,
          pinned: typeof patch.pinned === 'boolean' ? patch.pinned : undefined,
          unread: typeof patch.unread === 'boolean' ? patch.unread : undefined,
          title: stringField(patch.title), model: stringField(patch.model), workspace: stringField(patch.cwd ?? patch.workspace),
          archived: typeof patch.archived === 'boolean' ? patch.archived : undefined
        })
        const seen = (this.sessions.get(sid)?.revision ?? 0) >= result.revision
        this.remember(result)
        if (!seen) this.emit('session.updated', { ...sessionRow(result), session_id: sid, revision: result.revision }, result)
        return { ok: true, status: 'applied', ...sessionInfo(result, 0), info: sessionInfo(result, 0) }
      }
      case 'session.delete': {
        const revision = typeof params.expected_revision === 'number' ? params.expected_revision : handle?.revision
        if (revision == null) throw new WorkbenchRequestError('Refresh this conversation before deleting it.', 409)
        const result = await this.gateway.request('session.delete', {
          session_id: sid, expected_revision: revision, keep_pinned: params.keep_pinned === true,
          expected_generation: typeof params.expected_generation === 'number' ? params.expected_generation : handle?.execution_generation
        })
        this.sessions.delete(sid)
        this.scheduledRows.delete(sid)
        this.uploads.forgetSession(sid)
        return result
      }
      case 'image.attach':
      case 'image.attach_bytes':
      case 'file.attach':
        return this.uploads.attach(params, sid, method !== 'file.attach')
      case 'prompt.submit': {
        const uploads = this.uploads.resolve(params, sid)
        const inputId = stringField(params.submission_id ?? params.input_id) || crypto.randomUUID()
        const result = await this.gateway.request('prompt.submit', {
          session_id: sid, input_id: inputId, prompt: stringField(params.text ?? params.prompt) || '',
          model: stringField(params.model) || handle?.model || undefined,
          ...uploads.payload,
          ...(readOfflineOnly() ? { offline_only: true } : {})
        })
        if (result.admitted) {
          this.submissions.set(result.request_id, inputId)
          uploads.accepted()
          if (handle && !result.queued) handle.execution_generation = result.execution_generation
        }
        if (!result.admitted) {
          const reason = result.refusal_reason === 'agent_unavailable'
            ? 'This specialist is unavailable. Enable it in Agents or choose another chat.'
            : result.refusal_reason || 'The Gateway did not admit this message.'
          throw new WorkbenchRequestError(reason, 409)
        }
        return { ...result, ok: true, admission_id: result.request_id, submission_id: result.input_id,
          status: result.queued ? 'queued' : 'started', ref: { session_id: sid } }
      }
      case 'session.steer':
      case 'prompt.steer':
      case 'session.interrupt':
      case 'prompt.stop':
      case 'prompt.cancel': {
        const execution_generation = Number(params.execution_generation) || handle?.execution_generation || 0
        if (!execution_generation) throw new Error('This chat has no active turn.')
        const text = stringField(params.text ?? params.message)
        const result = text && method.endsWith('.steer')
          ? await this.gateway.request('prompt.steer', { session_id: sid, execution_generation, text })
          : await this.gateway.request('prompt.stop', { session_id: sid, execution_generation })
        if (!result.ok) throw new Error(result.detail || 'The Gateway did not accept this control.')
        return { ...result, interrupted: !method.endsWith('.steer') }
      }
      case 'prompt.queue_replace': return this.gateway.request('prompt.queue_replace', {
        session_id: sid, input_id: stringField(params.input_id ?? params.submission_id) || '', text: stringField(params.text) ?? null
      })
      case 'approval.respond': return this.respond(stringField(params.request_id) || '', params)
      case 'model.options': return modelOptions(this.api, handle?.model,
        handle ? handle.agent_id : stringField(params.profile) || socketProfile)
      case 'config.set': {
        if (params.key === 'approvals.mode') return approvalConfig(this.api, params, true)
        if (params.key !== 'model') return unsupported('This settings change')
        const model = String(params.value || '').replace(/\s--(?:session\b|provider\s+\S+)/g, '').trim()
        if (!model) throw new Error('Select a model first.')
        if (sid) {
          const next = await this.gateway.request('session.mutate', { session_id: sid, model })
          this.remember(next)
          this.emit('session.info', sessionInfo(next, 0), next)
          return { ok: true, model, provider: modelProvider(model), value: model, revision: next.revision, scope: 'session' }
        }
        guardLeadModel(socketProfile, params.profile, params.agent_id)
        await this.api('/v1/models/select', 'POST', { model })
        return { ok: true, model, provider: modelProvider(model), value: model, scope: 'profile' }
      }
      default: return undefined
    }
  }
}
