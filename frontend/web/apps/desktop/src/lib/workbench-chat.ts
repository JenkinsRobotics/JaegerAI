import { JaegerGatewayChat, type ChatGatewayEvent } from './jaeger-gateway-chat'
import type { PendingPromptEntry, PromptAttachment, SessionHandle, SessionSnapshotResult } from './jaeger-gateway-contract.generated'
import { type Fields, type GatewayApi, stringField, unsupported, WorkbenchRequestError } from './workbench-backend'
import { modelOptions, modelProvider } from './workbench-models'
import { defaultProfile, sessionInfo, sessionRow, sessionSnapshot } from './workbench-sessions'

export class WorkbenchChat {
  readonly gateway: JaegerGatewayChat
  readonly sessions = new Map<string, SessionHandle>()
  private readonly prompts = new Map<string, PendingPromptEntry>()
  private readonly turns = new Map<string, { request: string; length: number; reasoningLength: number }>()
  private readonly submissions = new Map<string, string>()
  private readonly attachments = new Map<string, { session: string; attachment: PromptAttachment }>()

  constructor(
    WebSocketType: typeof WebSocket,
    private readonly api: GatewayApi,
    private readonly deliver: (frame: Fields) => void,
    onDisconnect: () => void
  ) {
    this.gateway = new JaegerGatewayChat(WebSocketType, event => this.onEvent(event), () => {
      this.turns.clear()
      this.prompts.clear()
      onDisconnect()
    })
  }

  async list(includeArchived = false) {
    const response = await this.gateway.request('session.list', { include_archived: includeArchived, limit: 300 })
    return (response.sessions ?? []).map(handle => {
      this.remember(handle)
      return sessionRow(handle)
    })
  }

  async snapshot(sid: string): Promise<SessionSnapshotResult> {
    const response = await this.gateway.request('session.resume', { session_id: sid })
    this.remember(response.handle)
    return response
  }

  private remember(handle: SessionHandle) {
    const current = this.sessions.get(handle.session_id)
    if (!current || current.revision <= handle.revision) this.sessions.set(handle.session_id, handle)
  }

  private emit(type: string, payload: Fields, handle: SessionHandle, admissionId?: string) {
    this.deliver({ jsonrpc: '2.0', method: 'event', params: {
      type, payload, session_id: handle.session_id, profile: defaultProfile,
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
    const payload = prompt.kind === 'approval'
      ? { decision: ['yes', 'once', 'allow', 'approve'].includes(choice ?? '') ? 'approve' : 'deny', note: stringField(result.reason) }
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
    if (event.event === 'request.cancel') this.prompts.delete(event.payload.prompt_id)
    const handle = event.session_id ? this.sessions.get(event.session_id) : undefined
    if (!handle || (event.execution_generation ?? 0) < handle.execution_generation) return
    if (event.execution_generation != null) handle.execution_generation = event.execution_generation
    const requestId = 'request_id' in event.payload ? stringField(event.payload.request_id) : undefined
    const relay = (type: string, payload: Fields) => this.emit(type, payload, handle, requestId)
    switch (event.event) {
      case 'session.updated':
        handle.title = event.payload.title ?? handle.title
        handle.revision = event.payload.revision
        handle.model = event.payload.model ?? handle.model
        handle.archived = event.payload.archived ?? handle.archived
        relay('session.title_updated', { session_id: handle.session_id, title: handle.title })
        relay('session.updated', sessionRow(handle))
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
        const submissionId = this.submissions.get(request_id)
        this.submissions.delete(request_id)
        relay('message.complete', {
          text: content || error || '', error, turn_id: request_id, admission_id: request_id,
          status: error || verdict === 'interrupted' || verdict === 'cancelled' ? 'interrupted' : 'complete',
          persisted_turn: { row_ids: message_id == null ? [] : [message_id], final_assistant_row_id: message_id,
            complete: !error && verdict !== 'interrupted' && verdict !== 'cancelled', submission_id: submissionId }
        })
        relay('session.info', sessionInfo(handle, event.seq ?? 0))
        break
      }
      case 'tool.start':
        relay('tool.start', { ...event.payload, tool: event.payload.tool_name })
        break
      case 'tool.complete':
        relay('tool.complete', { ...event.payload, tool: event.payload.tool_name, output: event.payload.output_preview })
        break
    }
  }

  async rpc(method: string, params: Fields): Promise<unknown> {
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
      case 'session.create': {
        const snapshot = await this.gateway.request('session.create', {
          source: 'web', request_id: stringField(params.request_id), title: stringField(params.title),
          workspace: stringField(params.cwd ?? params.workspace)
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
      case 'session.mutate': {
        const patch = (params.payload || params.patch || params) as Fields
        const result = await this.gateway.request('session.mutate', {
          session_id: sid, expected_revision: typeof params.expected_revision === 'number' ? params.expected_revision : undefined,
          title: stringField(patch.title), model: stringField(patch.model), workspace: stringField(patch.cwd ?? patch.workspace),
          archived: typeof patch.archived === 'boolean' ? patch.archived : undefined
        })
        this.remember(result)
        return { ok: true, status: 'applied', ...sessionInfo(result, 0), info: sessionInfo(result, 0) }
      }
      case 'session.delete': {
        const result = await this.api(`/v1/sessions/${encodeURIComponent(sid)}`, 'DELETE')
        this.sessions.delete(sid)
        return result
      }
      case 'image.attach_bytes':
      case 'file.attach': {
        const dataUrl = stringField(params.data_url)?.match(/^data:([^;,]*);base64,(.*)$/s)
        const body = stringField(params.content_base64 ?? params.data_base64 ?? params.base64) ?? dataUrl?.[2]
        if (!body) return unsupported('Reading files directly from this device')
        const name = stringField(params.filename ?? params.name) || 'Attachment'
        const path = `workbench-attachment:${crypto.randomUUID()}`
        this.attachments.set(path, { session: sid, attachment: { name, mime_type: stringField(params.mime) ?? dataUrl?.[1], data_base64: body } })
        return { ok: true, attached: true, path, name, mime: params.mime, ref_text: `Attached file: ${name}` }
      }
      case 'prompt.submit': {
        if (params.truncate_before_user_ordinal || params.truncate_before_message_id || params.truncate_before_row_id) {
          return unsupported('Rewinding a conversation')
        }
        const contents = new Map<string, PromptAttachment>()
        for (const [path, staged] of this.attachments) if (staged.session === sid) contents.set(path, staged.attachment)
        for (const item of (Array.isArray(params.attachments) ? params.attachments : []) as Fields[]) {
          const path = stringField(item.path)
          if (path && !contents.has(path)) contents.set(path, { name: path.split('/').pop() || 'Attachment', mime_type: stringField(item.mime), path })
        }
        const inputId = stringField(params.submission_id ?? params.input_id) || crypto.randomUUID()
        const result = await this.gateway.request('prompt.submit', {
          session_id: sid, input_id: inputId, prompt: stringField(params.text ?? params.prompt) || '',
          model: stringField(params.model) || handle?.model || undefined,
          ...(contents.size ? { attachments: [...contents.values()] } : {})
        })
        if (result.admitted) {
          this.submissions.set(result.request_id, inputId)
          for (const path of contents.keys()) this.attachments.delete(path)
          if (handle && !result.queued) handle.execution_generation = result.execution_generation
        }
        if (!result.admitted) throw new WorkbenchRequestError(result.refusal_reason || 'The Gateway did not admit this message.', 409)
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
      case 'model.options': return modelOptions(this.api, handle?.model)
      case 'config.set': {
        if (params.key !== 'model') return unsupported('This settings change')
        const model = String(params.value || '').replace(/\s--(?:session\b|provider\s+\S+)/g, '').trim()
        if (!model) throw new Error('Select a model first.')
        if (sid) {
          const next = await this.gateway.request('session.mutate', { session_id: sid, model })
          this.remember(next)
          this.emit('session.info', sessionInfo(next, 0), next)
          return { ok: true, model, provider: modelProvider(model), value: model, revision: next.revision, scope: 'session' }
        }
        await this.api('/v1/models/select', 'POST', { model })
        return { ok: true, model, provider: modelProvider(model), value: model, scope: 'profile' }
      }
      default: return undefined
    }
  }
}
