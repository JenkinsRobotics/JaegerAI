import { useEffect, useState } from 'react'
import type { TabProps } from './shared'

type Row = Record<string, unknown>
const record = (v: unknown): v is Row => !!v && typeof v === 'object' && !Array.isArray(v)
const rows = (v: unknown): Row[] => Array.isArray(v) ? v.filter(record) : []
const count = (v: unknown): v is number => typeof v === 'number' && Number.isSafeInteger(v) && v >= 0
const format = (v: unknown) => count(v) ? v.toLocaleString() : '—'

function Ranking({ title, items, field }: { title: string; items: unknown; field: 'model' | 'skill' }) {
  const ranked = rows(items).flatMap(row => {
    const name = row[field]
    const value = field === 'skill' ? row.total_count :
      count(row.input_tokens) && count(row.output_tokens) ? row.input_tokens + row.output_tokens : null
    return typeof name === 'string' && name && count(value) ? [{ name, value }] : []
  }).sort((a, b) => b.value - a.value).slice(0, 6)
  return <section><h2>{title}</h2><div className="ns-card">
    {ranked.length ? ranked.map(({ name, value }) => <div className="ns-line" key={name}>
      <strong>{name}</strong><span>{format(value)} {field === 'model' ? 'tokens' : 'actions'}</span>
    </div>) : <div className="ns-line">{Array.isArray(items) && !items.length ? 'No activity reported.' : 'Breakdown unavailable.'}</div>}
  </div></section>
}

function Report({ data }: { data: Row }) {
  const totals = record(data.totals) ? data.totals : {}
  const daily = rows(data.daily).flatMap(({ day, input_tokens: input, output_tokens: output }) =>
    typeof day === 'string' && count(input) && count(output) ? [{ day, input, output }] : []
  ).sort((a, b) => a.day.localeCompare(b.day))
  const peak = daily.reduce((max, d) => Math.max(max, d.input + d.output), 1)
  return <>
    <div className="ns-line" style={{ flexWrap: 'wrap' }}>
      <div><strong>Sessions</strong><p>{format(totals.total_sessions)}</p></div>
      <div><strong>API calls</strong><p>{format(totals.total_api_calls)}</p></div>
      <div><strong>Tokens (in / out)</strong><p>{format(totals.total_input)} / {format(totals.total_output)}</p></div>
    </div>
    <div className="ns-line"><div style={{ width: '100%' }}>
      <strong>Daily tokens</strong>
      {daily.length ? <>
        <p><span style={{ color: '#629cf1' }}>■</span> Input　<span style={{ color: '#32ae88' }}>■</span> Output</p>
        <div style={{ display: 'flex', gap: 1, height: 96 }}>
          {daily.map(({ day, input, output }) => {
            const label = `${day}: ${format(input)} in, ${format(output)} out`
            return <div key={day} role="img" aria-label={label} title={label}
              style={{ display: 'flex', flex: 1, flexDirection: 'column', justifyContent: 'end' }}>
              <div style={{ background: '#629cf1', height: `${100 * input / peak}%` }} />
              <div style={{ background: '#32ae88', height: `${100 * output / peak}%` }} />
            </div>
          })}
        </div>
        <p style={{ display: 'flex', justifyContent: 'space-between' }}>{daily[0].day}<span>{daily.length > 1 && daily.at(-1)?.day}</span></p>
      </> : <p>{Array.isArray(data.daily) && !data.daily.length ? 'No daily activity reported.' : 'Daily activity unavailable.'}</p>}
    </div></div>
    <Ranking title="Top models" items={data.by_model} field="model" />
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
      if (!settings) return null
      // The gateway aggregates all scopes once; never sum shared provider allowances.
      const data = days === 30 && !agent ? await settings.read('usage') :
        await settings.action('usage', 'analytics', { period_days: days, agent_id: agent || 'all' })
      if (data.ok === false || data.available === false || data.period_days !== days ||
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
      </> : <div className="ns-line" role="status">{gateway?.settings && report === undefined ? 'Loading usage…' : `Usage is unavailable for the last ${days} days.`}</div>}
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
