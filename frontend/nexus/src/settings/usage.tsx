import { useEffect, useState } from 'react'
import type { TabProps } from './shared'

type Row = Record<string, unknown>
const record = (v: unknown): v is Row => !!v && typeof v === 'object' && !Array.isArray(v)
const rows = (v: unknown): Row[] => Array.isArray(v) ? v.filter(record) : []
const count = (v: unknown): v is number => typeof v === 'number' && Number.isSafeInteger(v) && v >= 0
const finiteNonNeg = (v: unknown): v is number => typeof v === 'number' && Number.isFinite(v) && v >= 0
const format = (v: unknown) => count(v) ? v.toLocaleString() : '—'

function formatUsd(v: unknown): string {
  if (!finiteNonNeg(v)) return '—'
  if (v === 0) return '$0.00'
  if (v < 0.01) return '$' + v.toFixed(4)
  return '$' + v.toFixed(2)
}

function formatLatency(v: unknown): string {
  if (!count(v)) return '—'
  if (v >= 1000) return (v / 1000).toFixed(2) + ' s'
  return v.toLocaleString() + ' ms'
}

function Ranking({ title, items, field }: { title: string; items: unknown; field: 'model' | 'skill' | 'tool' }) {
  const ranked = rows(items).flatMap(row => {
    const name = row[field]
    const value = field === 'model'
      ? (count(row.input_tokens) && count(row.output_tokens) ? row.input_tokens + row.output_tokens : null)
      : row.total_count
    if (typeof name !== 'string' || !name || !count(value)) return []
    const provider = field === 'model' && typeof row.provider === 'string' && row.provider ? row.provider : ''
    const calls = field === 'model' && count(row.api_calls) ? row.api_calls : null
    const cost = field === 'model' && finiteNonNeg(row.estimated_cost_usd) ? row.estimated_cost_usd : null
    const latency = field === 'model' && count(row.avg_latency_ms) && row.avg_latency_ms > 0 ? row.avg_latency_ms : null
    const errors = field === 'model' && count(row.error_count) && row.error_count > 0 ? row.error_count : null
    return [{ name, provider, value, calls, cost, latency, errors }]
  }).sort((a, b) => b.value - a.value).slice(0, 6)
  const unit = field === 'model' ? 'tokens' : field === 'tool' ? 'calls' : 'actions'
  return <section><h2>{title}</h2><div className="ns-card">
    {ranked.length ? ranked.map(({ name, provider, value, calls, cost, latency, errors }) => <div className="ns-line" key={provider ? provider + ':' + name : name}>
      <div>
        <strong>{name}</strong>
        {(provider || calls !== null || latency !== null || errors !== null) && <p>
          {[
            provider || null,
            calls !== null ? calls.toLocaleString() + ' calls' : null,
            latency !== null ? formatLatency(latency) + ' avg' : null,
            errors !== null ? errors.toLocaleString() + ' errors' : null,
          ].filter(Boolean).join(' · ')}
        </p>}
      </div>
      <span>
        {format(value)} {unit}
        {cost !== null && cost > 0 ? ' · ' + formatUsd(cost) : ''}
      </span>
    </div>) : <div className="ns-line">{Array.isArray(items) && !items.length ? 'No activity reported.' : 'Breakdown unavailable.'}</div>}
  </div></section>
}

function Report({ data }: { data: Row }) {
  const totals = record(data.totals) ? data.totals : {}
  const activity = record(data.activity) ? data.activity : null
  const daily = rows(data.daily).flatMap(({
    day,
    input_tokens: input,
    output_tokens: output,
    api_calls: calls,
    estimated_cost_usd: cost,
    error_count: errors,
  }) =>
    typeof day === 'string' && count(input) && count(output)
      ? [{
          day,
          input,
          output,
          calls: count(calls) ? calls : null,
          cost: finiteNonNeg(cost) ? cost : null,
          errors: count(errors) ? errors : null,
        }]
      : []
  ).sort((a, b) => a.day.localeCompare(b.day))
  const peak = daily.reduce((max, d) => Math.max(max, d.input + d.output), 1)
  const hasCached = count(totals.total_cached) && totals.total_cached > 0
  const hasCost = finiteNonNeg(totals.estimated_cost_usd)
  const hasLatency = count(totals.avg_latency_ms)
  const hasErrors = count(totals.error_count)
  const hasRateLimited = count(totals.rate_limited_count) && totals.rate_limited_count > 0

  return <>
    <div className="ns-line" style={{ flexWrap: 'wrap' }}>
      <div><strong>Sessions</strong><p>{format(totals.total_sessions)}</p></div>
      <div><strong>API calls</strong><p>{format(totals.total_api_calls)}</p></div>
      <div>
        <strong>Tokens (in / out)</strong>
        <p>{format(totals.total_input)} / {format(totals.total_output)}{hasCached ? ' (' + format(totals.total_cached) + ' cached)' : ''}</p>
      </div>
      {hasCost && <div><strong>Est. cost</strong><p>{formatUsd(totals.estimated_cost_usd)}</p></div>}
      {hasLatency && <div><strong>Avg latency</strong><p>{formatLatency(totals.avg_latency_ms)}</p></div>}
      {hasErrors && <div>
        <strong>Errors</strong>
        <p>{format(totals.error_count)}{hasRateLimited ? ' (' + format(totals.rate_limited_count) + ' rate-limited)' : ''}</p>
      </div>}
    </div>
    {activity && (count(activity.active_days) || finiteNonNeg(activity.sessions_per_day) || typeof activity.peak_day === 'string') && (
      <div className="ns-line" style={{ flexWrap: 'wrap' }}>
        {count(activity.active_days) && <div><strong>Active days</strong><p>{format(activity.active_days)}</p></div>}
        {finiteNonNeg(activity.sessions_per_day) && <div><strong>Sessions / day</strong><p>{activity.sessions_per_day.toFixed(2)}</p></div>}
        {typeof activity.peak_day === 'string' && activity.peak_day && (
          <div>
            <strong>Peak day</strong>
            <p>{activity.peak_day}{count(activity.peak_tokens) && activity.peak_tokens > 0 ? ' (' + format(activity.peak_tokens) + ' tokens)' : ''}</p>
          </div>
        )}
      </div>
    )}
    <div className="ns-line"><div style={{ width: '100%' }}>
      <strong>Daily tokens</strong>
      {daily.length ? <>
        <p><span style={{ color: '#629cf1' }}>■</span> Input　<span style={{ color: '#32ae88' }}>■</span> Output</p>
        <div style={{ display: 'flex', gap: 1, height: 96 }}>
          {daily.map(({ day, input, output, calls, cost, errors }) => {
            const extras = [
              calls !== null ? format(calls) + ' calls' : null,
              cost !== null && cost > 0 ? formatUsd(cost) : null,
              errors !== null && errors > 0 ? format(errors) + ' errors' : null,
            ].filter(Boolean).join(', ')
            const label = day + ': ' + format(input) + ' in, ' + format(output) + ' out' + (extras ? ' (' + extras + ')' : '')
            return <div key={day} role="img" aria-label={label} title={label}
              style={{ display: 'flex', flex: 1, flexDirection: 'column', justifyContent: 'end' }}>
              <div style={{ background: '#629cf1', height: (100 * input / peak) + '%' }} />
              <div style={{ background: '#32ae88', height: (100 * output / peak) + '%' }} />
            </div>
          })}
        </div>
        <p style={{ display: 'flex', justifyContent: 'space-between' }}>{daily[0].day}<span>{daily.length > 1 && daily.at(-1)?.day}</span></p>
      </> : <p>{Array.isArray(data.daily) && !data.daily.length ? 'No daily activity reported.' : 'Daily activity unavailable.'}</p>}
    </div></div>
    <Ranking title="Top models" items={data.by_model} field="model" />
    {record(data.tools) && <Ranking title="Top tools" items={data.tools.top_tools} field="tool" />}
    <Ranking title="Top skills" items={record(data.skills) ? data.skills.top_skills : undefined} field="skill" />
  </>
}

export default function Page({ gateway, open }: TabProps) {
  const [days, setDays] = useState(30)
  const [agent, setAgent] = useState('')
  const [agents, setAgents] = useState<{ id: string; name: string }[]>([])
  const [refresh, setRefresh] = useState(0)
  const [report, setReport] = useState<Row | null>()
  const [quotas, setQuotas] = useState<Map<string, number> | null>(null)

  useEffect(() => {
    let current = true
    setQuotas(null)
    async function loadAgents() {
      const list = await gateway?.navigation?.agents()
      if (!current) return
      const unique = new Map((list ?? []).filter(a => a.id && a.name).map(a => [a.id, a]))
      setAgents([...unique.values()])
      if (list) setAgent(id => unique.has(id) ? id : '')
    }
    async function loadQuotas() {
      const remaining = new Map<string, number>()
      for (const model of await gateway?.listModels() ?? []) {
        const name = model.providerLabel || model.provider
        const percent = model.usage?.remaining_percent
        if (name && typeof percent === 'number' && percent >= 0 && percent <= 100) remaining.set(name, percent)
      }
      if (current) setQuotas(remaining)
    }
    void loadAgents().catch(() => { if (current) setAgents([]) })
    void loadQuotas().catch(() => { if (current) setQuotas(new Map()) })
    return () => { current = false }
  }, [gateway, refresh])

  useEffect(() => {
    let current = true
    setReport(undefined)
    async function load() {
      const settings = gateway?.settings
      let data: Row | null = null
      if (settings) {
        try {
          // The gateway aggregates all scopes once; never sum shared provider allowances.
          data = days === 30 && !agent ? await settings.read('usage') :
            await settings.action('usage', 'analytics', { period_days: days, agent_id: agent || 'all' })
        } catch {
          data = null
        }
      }
      if (!data && gateway?.getMonitoringInsights) {
        data = await gateway.getMonitoringInsights({ days, agentId: agent || 'all' }) as unknown as Row
      }
      if (!data || data.ok === false || data.available === false || data.period_days !== days ||
          (data.agent_id ?? 'all') !== (agent || 'all') || !record(data.totals)) return null
      const totals = data.totals
      return [totals.total_sessions, totals.total_api_calls, totals.total_input, totals.total_output].some(count) ? data : null
    }
    void load().then(data => { if (current) setReport(data) }, () => { if (current) setReport(null) })
    return () => { current = false }
  }, [gateway, days, agent, refresh])

  return <>
    <section><h2>Jaeger activity</h2><div className="ns-card">
      <div className="ns-line" style={{ flexWrap: 'wrap' }}>
        <div role="group" aria-label="Period">
          {[7, 30, 90].map(n => <button key={n} type="button" aria-pressed={days === n}
            disabled={days === n} onClick={() => { setReport(undefined); setDays(n) }}>{n} days</button>)}
        </div>
        <select aria-label="Agent" value={agent} disabled={!agents.length && !agent}
          onChange={e => { setReport(undefined); setAgent(e.target.value) }}>
          <option value="">All agents</option>
          {agent && !agents.length && <option value={agent}>Selected agent unavailable</option>}
          {agents.map(a => <option key={a.id} value={a.id}>{a.name}</option>)}
        </select>
        <button type="button" onClick={() => setRefresh(n => n + 1)}>{report === null ? 'Retry' : 'Refresh'}</button>
      </div>
      {report ? <>
        {(report.partial === true || !!report.error) && <p role="status">Only part of the requested activity was reported.</p>}
        <Report data={report} />
      </> : <div className="ns-line" role="status">{(gateway?.settings || gateway?.getMonitoringInsights) && report === undefined ? 'Loading usage…' : 'Usage is unavailable for the last ' + days + ' days.'}</div>}
    </div></section>
    <section><h2>Provider accounts</h2><div className="ns-card">
      <div className="ns-line"><div><strong>Current allowance</strong><p>Account limits may be shared across agents and are independent of the activity filters.</p></div>
        <button type="button" onClick={() => open('billing')}>Billing</button>
      </div>
      {quotas?.size ? [...quotas].map(([name, percent]) => <div className="ns-line" key={name}>
        <strong>{name}</strong><span>{percent}% remaining</span>
      </div>) : <div className="ns-line" role="status">{quotas ? 'Provider allowances unavailable.' : 'Loading allowances…'}</div>}
    </div></section>
  </>
}
