import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'

import { Button } from '@/components/ui/button'
import { SegmentedControl } from '@/components/ui/segmented-control'
import { useI18n } from '@/i18n'
import { queryClient } from '@/lib/query-client'
import { gatewayApi } from '@/lib/workbench-backend'

import { SettingsContent } from '../primitives'
import { SettingsCard, SettingsOverview, SettingsPageDescription } from '../settings-card'

type Ledger = {
  total_calls: number
  total_estimated_cost_usd?: number | null
  window_days?: number
  models: {
    model_id: string
    provider: string
    calls: number
    prompt_tokens?: number | null
    completion_tokens?: number | null
    avg_latency_ms?: number | null
    total_cost_usd?: number | null
  }[]
}

const api = gatewayApi((input, init) => window.fetch(input, init))
const dollars = new Intl.NumberFormat('en-US', { style: 'currency', currency: 'USD', maximumFractionDigits: 6 })
const reported = (value?: number | null): value is number =>
  typeof value === 'number' && Number.isFinite(value) && value >= 0
const estimate = (value?: number | null) => reported(value) ? dollars.format(value) : 'Unavailable'
const tokens = (value?: number | null) => reported(value) ? value.toLocaleString() : 'Unavailable'
const latency = (value?: number | null) => {
  if (!reported(value) || !value) return 'Unavailable'
  return value < 1000 ? value.toLocaleString() + ' ms' : (value / 1000).toFixed(1) + ' s'
}

function checkedLedger(ledger: Ledger, period: number) {
  if (
    !Array.isArray(ledger?.models) ||
    (ledger.window_days != null && ledger.window_days !== period) ||
    !Number.isSafeInteger(ledger.total_calls) ||
    ledger.models.some(row =>
      !row?.model_id || !Number.isSafeInteger(row.calls) || row.calls < 1
    ) ||
    ledger.models.reduce((calls, row) => calls + row.calls, 0) !== ledger.total_calls
  ) throw new Error('Inconsistent usage data')
  return ledger
}

/** The local ledger covers the whole Gateway. Asking once per profile would multiply the totals. */
export function LocalUsage() {
  const { t } = useI18n()
  const [period, setPeriod] = useState(30)
  const usage = useQuery({
    queryKey: ['jaeger', 'usage', period],
    queryFn: async () => {
      const result = await api<{ ledger: Ledger }>(`/v1/models/telemetry?live=0&window_days=${period}`)
      return checkedLedger(result.ledger, period)
    },
    retry: false,
    staleTime: 0
  }, queryClient)

  return (
    <SettingsContent>
      <SettingsPageDescription>
        This Gateway records model calls across all agents. Per-agent counts and billed amounts are unavailable.
        Token counts may be estimated. Calls without pricing can appear as $0.00.
      </SettingsPageDescription>
      <SettingsOverview>
        <SettingsCard>
          <div className="usage-settings-toolbar">
            <SegmentedControl
              onChange={id => setPeriod(Number(id))}
              options={[7, 30, 90].map(value => ({ id: String(value), label: t.commandCenter.days(value) }))}
              value={String(period)}
            />
            <Button disabled={usage.isFetching} onClick={() => void usage.refetch()} size="xs">Refresh</Button>
          </div>
          <div className="global-settings-card-body usage-settings-panel" aria-live="polite" aria-busy={usage.isFetching}>
            {usage.isError ? <p role="alert">Could not load recorded usage. Try refreshing.</p>
              : !usage.data ? <p>Loading usage…</p>
              : !usage.data.models.length ? <p>No model calls recorded in this period.</p>
              : (
                <div className="overflow-x-auto">
                  <table className="w-full text-right text-sm tabular-nums">
                    <caption className="py-3 text-left font-medium">
                      <span>{usage.data.total_calls.toLocaleString()} {usage.data.total_calls === 1 ? 'model call' : 'model calls'}</span>
                      {' · '}Estimated total {estimate(usage.data.total_estimated_cost_usd)}
                    </caption>
                    <thead><tr>
                      <th className="text-left">Model</th><th>Calls</th><th>Input tokens</th><th>Output tokens</th><th>Avg. time</th><th>Estimated cost</th>
                    </tr></thead>
                    <tbody>{usage.data.models.map(row => (
                      <tr className="border-t" key={JSON.stringify([row.model_id, row.provider])}>
                        <th className="py-3 text-left font-normal" scope="row">
                          {row.model_id}<span className="block text-xs text-muted-foreground">{row.provider}</span>
                        </th>
                        <td>{row.calls.toLocaleString()}</td>
                        <td>{tokens(row.prompt_tokens)}</td>
                        <td>{tokens(row.completion_tokens)}</td>
                        <td>{latency(row.avg_latency_ms)}</td>
                        <td>{estimate(row.total_cost_usd)}</td>
                      </tr>
                    ))}</tbody>
                  </table>
                </div>
              )}
          </div>
        </SettingsCard>
      </SettingsOverview>
    </SettingsContent>
  )
}
