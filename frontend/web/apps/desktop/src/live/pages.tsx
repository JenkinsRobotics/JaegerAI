import { useMutation } from '@tanstack/react-query'
import { useRef, useState } from 'react'
import type { ExtensionState } from '../lib/jaeger-gateway-contract.generated'
import { api, errorMessage, useGateway } from './api'

type Row = Record<string, unknown>
const label = (value: unknown) => typeof value === 'string' || typeof value === 'number' ? String(value) : ''

function rowsAt(data: Record<string, Row[] | Record<string, Row>> | undefined, field: string): Row[] {
  const value = data?.[field]
  if (Array.isArray(value)) return value
  return value ? Object.entries(value).map(([name, row]) => ({ name, ...row })) : []
}

function GatewayList({ title, path, field, labelFields, detailFields = [] }: {
  title: string
  path: string
  field: string
  labelFields: string[]
  detailFields?: string[]
}) {
  const data = useGateway<Record<string, Row[] | Record<string, Row>>>(path)
  const rows = rowsAt(data.data, field)
  return <section className="live-card">
    <h2>{title}</h2>
    {data.error && <p role="alert">{errorMessage(data.error)}</p>}
    {data.isPending && <p role="status">Loading…</p>}
    {data.isSuccess && !rows.length && <p>No entries.</p>}
    {rows.map((row, index) => <div className="live-list-row" key={label(row.id || row.name) || index}>
      <strong>{labelFields.map(fieldName => label(row[fieldName])).find(Boolean) || 'Unnamed'}</strong>
      <span>{detailFields.map(fieldName => label(row[fieldName])).filter(Boolean).join(' · ')}</span>
    </div>)}
  </section>
}

export function Agents() {
  const identity = useGateway<{ identity: { ai_name: string } }>('/v1/identity')
  const bots = useGateway<{ bots: { bot_id: string; name: string; model_override?: string }[] }>('/v1/bots')
  const [name, setName] = useState('')
  const [model, setModel] = useState('')
  const create = useMutation({
    mutationFn: () => api('/v1/bots', { method: 'POST', body: { name: name.trim(), model_override: model.trim() } }),
    onSuccess: async () => { setName(''); setModel(''); await bots.refetch() }
  })
  return <>
    <section className="live-card">
      <h2>Default agent</h2>
      {identity.error ? <p role="alert">{errorMessage(identity.error)}</p> : <p>{identity.data?.identity.ai_name}</p>}
    </section>
    <GatewayList title="Specialist agents" path="/v1/acp/agents" field="agents" labelFields={['display_name', 'label', 'agent_id']} detailFields={['status']} />
    <section className="live-card">
      <h2>Custom agents</h2>
      <form className="live-controls" onSubmit={event => { event.preventDefault(); create.mutate() }}>
        <input aria-label="Agent name" required value={name} onChange={event => setName(event.target.value)} />
        <input aria-label="Agent model" value={model} onChange={event => setModel(event.target.value)} placeholder="Gateway default" />
        <button disabled={create.isPending || !name.trim()}>Create agent</button>
      </form>
      {(bots.error || create.error) && <p role="alert">{errorMessage(bots.error || create.error)}</p>}
      {bots.data?.bots.map(bot => <div className="live-list-row" key={bot.bot_id}>
        <strong>{bot.name}</strong><span>{bot.model_override || 'Gateway default'}</span>
      </div>)}
    </section>
    <GatewayList title="Skills" path="/v1/skills" field="skills" labelFields={['name', 'id']} detailFields={['description']} />
  </>
}

export function Connections() {
  type Delivery = { message_id: string; channel: string; recipient: string; body: string; status: string; receipt: { retryable?: boolean } }
  const messaging = useGateway<{ channels: { configured_adapters?: string[] }; outbox: Delivery[] }>('/v1/channels/status')
  const update = useMutation({
    mutationFn: ({ id, delivered, retry }: { id: string; delivered?: boolean; retry?: boolean }) =>
      api(`/v1/channels/messages/${encodeURIComponent(id)}/${delivered === undefined ? 'approve' : 'reconcile'}`, {
        method: 'POST', body: delivered === undefined ? { retry: Boolean(retry) } : { delivered }
      }),
    onSuccess: () => messaging.refetch()
  })
  const adapters = messaging.data?.channels?.configured_adapters ?? []
  return <>
    <GatewayList title="MCP servers" path="/v1/mcp/servers" field="servers" labelFields={['name']} detailFields={['transport', 'status']} />
    <section className="live-card">
      <h2>Messaging</h2>
      {messaging.isPending && <p role="status">Loading channels…</p>}
      {(messaging.error || update.error) && <p role="alert">{errorMessage(messaging.error || update.error)}</p>}
      {messaging.isSuccess && <p>{adapters.length ? adapters.join(', ') : 'No messaging adapters configured.'}</p>}
      {messaging.data?.outbox.map(message => <section className="live-card" key={message.message_id}>
        <strong>{message.channel} · {message.recipient}</strong>
        <p>{message.body}</p>
        {message.status === 'delivery_unknown' ? <>
          <p>Delivery unknown. Check the destination before recording what happened.</p>
          <button disabled={update.isPending} onClick={() => update.mutate({ id: message.message_id, delivered: true })}>Record as delivered</button>{' '}
          <button disabled={update.isPending} onClick={() => update.mutate({ id: message.message_id, delivered: false })}>Record as undelivered</button>
        </> : <>
          <p>{({ queued_for_approval: 'Awaiting approval', sending: 'Sending', sent: 'Delivered', reviewed_not_sent: 'Confirmed undelivered',
            not_sent: 'Delivery did not start', dry_run: 'Dry run' } as Record<string, string>)[message.status] || message.status}</p>
          {message.status === 'queued_for_approval' && adapters.includes(message.channel) &&
            <button disabled={update.isPending} onClick={() => update.mutate({ id: message.message_id })}>Approve and send</button>}
          {message.status === 'not_sent' && message.receipt.retryable && adapters.includes(message.channel) &&
            <button disabled={update.isPending} onClick={() => update.mutate({ id: message.message_id, retry: true })}>Retry delivery</button>}
        </>}
      </section>)}
    </section>
  </>
}

export function Extensions({ extensions, refresh }: {extensions: ExtensionState[]; refresh: () => Promise<unknown>}) {
  const toggle = useMutation({
    mutationFn: (item: ExtensionState) =>
      api<{ extension: ExtensionState }>(`/v1/extensions/${encodeURIComponent(item.id)}`, {
        method: 'PUT', body: { enabled: !item.enabled }
      }),
    onSuccess: () => refresh()
  })
  const health = useMutation({
    mutationFn: (item: ExtensionState) => api<{ extension: ExtensionState }>(`/v1/extensions/${encodeURIComponent(item.id)}/health`),
    onSuccess: () => refresh()
  })
  return <section className="live-card">
    <h2>Installed and available extensions</h2>
    {toggle.error && <p role="alert">{errorMessage(toggle.error)}</p>}
    {health.error && <p role="alert">{errorMessage(health.error)}</p>}
    {extensions.map(item => <div className="live-list-row live-extension" key={item.id}>
      <div><strong>{item.label}</strong><p>{item.description}</p>
        {item.enabled && item.healthy !== null && <small>{item.healthy ? 'Ready' : 'Needs attention'}</small>}
        {item.detail && <small>{item.detail}</small>}
      </div>
      <div>
        {item.enabled && <button disabled={health.isPending} aria-label={`Check ${item.label} health`}
          onClick={() => health.mutate(item)}>Check health</button>}{' '}
        <button disabled={!item.installed || toggle.isPending} aria-label={`${item.enabled ? 'Disable' : 'Enable'} ${item.label}`}
          onClick={() => toggle.mutate(item)}>{item.installed ? (item.enabled ? 'Disable' : 'Enable') : 'Unavailable'}</button>
      </div>
    </div>)}
  </section>
}

export function Library() {
  const data = useGateway<{ artifacts: { id: string; name: string; path: string; category: string }[] }>('/v1/artifacts')
  return <section className="live-card">
    <h2>Workspace artifacts</h2>
    {data.error && <p role="alert">{errorMessage(data.error)}</p>}
    {data.isPending && <p role="status">Loading…</p>}
    {data.isSuccess && !data.data.artifacts.length && <p>No artifacts yet.</p>}
    {data.data?.artifacts.map(item => <div className="live-list-row" key={item.id}>
      <a href={`/v1/artifacts/file?path=${encodeURIComponent(item.path)}`} download>{item.name}</a>
      <span>{item.category}</span>
    </div>)}
  </section>
}

export function Routines() {
  const path = '/v1/sessions/sess_jaeger_chat/jobs'
  const jobs = useGateway<{ jobs: { job_id: string; prompt: string; status: string }[] }>(path, 5000)
  const [prompt, setPrompt] = useState('')
  const [when, setWhen] = useState('')
  const create = useMutation({
    mutationFn: () => api(path, { method: 'POST', body: {
      prompt: prompt.trim(), due_at: new Date(when).getTime() / 1000
    } }),
    onSuccess: async () => { setPrompt(''); setWhen(''); await jobs.refetch() }
  })
  return <section className="live-card">
    <h2>Scheduled jobs</h2>
    <form className="live-controls" onSubmit={event => { event.preventDefault(); create.mutate() }}>
      <input aria-label="Routine prompt" required value={prompt} onChange={event => setPrompt(event.target.value)} />
      <input aria-label="Run at" required type="datetime-local" value={when} onChange={event => setWhen(event.target.value)} />
      <button disabled={create.isPending || !prompt.trim() || !when}>Schedule</button>
    </form>
    {(jobs.error || create.error) && <p role="alert">{errorMessage(jobs.error || create.error)}</p>}
    {jobs.data?.jobs.map(job => <div className="live-list-row" key={job.job_id}>
      <strong>{job.prompt}</strong><span>{job.status}</span>
    </div>)}
  </section>
}

export function Notifications() {
  return <>
    <GatewayList title="Pending approvals" path="/v1/approvals" field="approvals" labelFields={['tool_name', 'approval_id']} detailFields={['status']} />
    <GatewayList title="Recent runs" path="/v1/live/tasks" field="recent" labelFields={['title', 'prompt', 'request_id']} detailFields={['status']} />
  </>
}

export function Settings({ theme, onTheme }: { theme: string; onTheme: (value: string) => void }) {
  const unavailable = useRef<HTMLDialogElement>(null)
  const identity = useGateway<{ identity: { owner_name?: string } }>('/v1/identity')
  const [owner, setOwner] = useState<string>()
  const save = useMutation({
    mutationFn: (name: string) => api('/v1/identity', { method: 'PUT', body: { owner_name: name } }),
    onSuccess: async () => { await identity.refetch(); setOwner(undefined) }
  })
  return <>
    <section className="live-card">
      <h2>Account & plan</h2>
      <button onClick={() => unavailable.current?.showModal()}>Sign in</button>
      <dialog ref={unavailable} className="live-card" aria-label="Jaeger account unavailable">
        <h2>Jaeger account unavailable</h2>
        <p>Account sign-in, plans, and payments will be available when the Jaeger account service is connected.</p>
        <form method="dialog"><button>Done</button></form>
      </dialog>
    </section>
    <section className="live-card">
      <h2>Identity & appearance</h2>
      {identity.error && <p role="alert">{errorMessage(identity.error)}</p>}
      {save.error && <p role="alert">{errorMessage(save.error)}</p>}
      <label>Owner name <input value={owner ?? identity.data?.identity.owner_name ?? ''}
        onChange={event => setOwner(event.target.value)} /></label>
      <button disabled={!owner?.trim() || save.isPending} onClick={() => save.mutate(owner!.trim())}>Save owner name</button>
      <label>Appearance <select value={theme} onChange={event => onTheme(event.target.value)}>
        <option value="system">System</option><option value="light">Light</option><option value="dark">Dark</option>
      </select></label>
    </section>
    <GatewayList title="Providers" path="/v1/models/providers" field="providers" labelFields={['label', 'id', 'provider']} detailFields={['status']} />
    <GatewayList title="Memory facts" path="/v1/memory/facts" field="facts" labelFields={['key', 'id']} detailFields={['value']} />
    <GatewayList title="Approval rules" path="/v1/permissions/rules" field="rules" labelFields={['tool_name', 'rule_id']} detailFields={['decision']} />
    <GatewayList title="System diagnostics" path="/v1/system/subsystems" field="subsystems" labelFields={['name']} detailFields={['status', 'detail']} />
  </>
}
