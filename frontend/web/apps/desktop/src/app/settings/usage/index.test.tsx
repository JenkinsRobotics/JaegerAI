import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { afterEach, expect, it, vi } from 'vitest'

import type { AnalyticsResponse } from '@/hermes'
import { queryClient } from '@/lib/query-client'

import type { AgentUsageScope } from './load'

import { UsageSettings } from './index'

const AGENTS = [
  {
    connectionId: 'local',
    gateway: 'Workstation',
    id: '["local","default"]',
    label: 'Alpha',
    profile: 'default'
  },
  {
    connectionId: 'local',
    gateway: 'Workstation',
    id: '["local","research"]',
    label: 'Research',
    profile: 'research'
  }
]

const mocks = vi.hoisted(() => ({
  loadUsageAnalytics: vi.fn<
    (period: number, scopes: AgentUsageScope[]) => Promise<{ error: string; usage: AnalyticsResponse }>
  >(async () => ({
    error: '',
    usage: {
      by_model: [],
      daily: [],
      period_days: 30,
      skills: {
        summary: { distinct_skills_used: 0, total_skill_actions: 0, total_skill_edits: 0, total_skill_loads: 0 },
        top_skills: []
      },
      totals: {
        total_actual_cost: 0,
        total_api_calls: 3,
        total_cache_read: 0,
        total_estimated_cost: 0,
        total_input: 100,
        total_output: 50,
        total_reasoning: 0,
        total_sessions: 4
      }
    }
  }))
}))

vi.mock('./load', () => ({ loadUsageAnalytics: mocks.loadUsageAnalytics }))

vi.mock('../../chat/sidebar/use-simplified-agents', () => ({
  useSimplifiedAgents: () => ({ agents: AGENTS }),
  useSimplifiedOwner: () => 'local'
}))

vi.mock('../billing/use-billing-state', () => ({
  FALLBACK_PORTAL_BILLING_URL: 'https://portal.example/billing',
  useBillingState: () => ({ data: { data: { portal_url: 'https://portal.example/billing' }, ok: true } })
}))

afterEach(() => {
  cleanup()
  queryClient.clear()
  mocks.loadUsageAnalytics.mockClear()
  vi.unstubAllGlobals()
})

it('fetches once with the deduplicated machine scopes and settles without a render loop', async () => {
  render(
    <MemoryRouter>
      <UsageSettings />
    </MemoryRouter>
  )

  expect(await screen.findByText('4')).toBeTruthy()
  await waitFor(() => expect(mocks.loadUsageAnalytics).toHaveBeenCalledTimes(1))
  const settle = Promise.withResolvers<void>()
  setTimeout(settle.resolve, 50)
  await settle.promise
  expect(mocks.loadUsageAnalytics).toHaveBeenCalledTimes(1)

  const scopes = mocks.loadUsageAnalytics.mock.calls[0]?.[1]

  expect(scopes).toEqual([
    { connectionId: 'local', profile: 'default' },
    { connectionId: 'local', profile: 'research' }
  ])
})

it('reads the local ledger once for the whole Gateway without polling remote providers', async () => {
  vi.stubGlobal('__JAEGER_WORKBENCH__', true)
  const fetcher = vi.fn(async () => Response.json({ ledger: {
    total_calls: 2,
    models: [{ model_id: 'local-model', provider: 'ollama', calls: 2, prompt_tokens: 120, completion_tokens: 10, avg_latency_ms: 1300 }]
  } }))
  vi.stubGlobal('fetch', fetcher)
  render(<MemoryRouter><UsageSettings /></MemoryRouter>)
  expect(await screen.findByText('2 model calls')).toBeTruthy()
  expect(screen.getByText('local-model')).toBeTruthy()
  expect(screen.getByText('Estimated cost')).toBeTruthy()
  expect(screen.getByText('Unavailable')).toBeTruthy()
  expect(fetcher).toHaveBeenCalledTimes(1)
  expect(fetcher).toHaveBeenCalledWith('/v1/models/telemetry?live=0&window_days=30', expect.anything())
  expect(mocks.loadUsageAnalytics).not.toHaveBeenCalled()
})

it('separates a confirmed empty ledger, partial metrics and unavailable data', async () => {
  vi.stubGlobal('__JAEGER_WORKBENCH__', true)
  const ledger = {
    window_days: 7, total_calls: 1, total_estimated_cost_usd: 0.000004,
    models: [{ model_id: 'local', provider: 'edge', calls: 1, prompt_tokens: 0, completion_tokens: null,
      avg_latency_ms: 15, total_cost_usd: 0.000004 }]
  }
  const fetcher = vi.fn()
    .mockResolvedValueOnce(Response.json({ ledger: { models: [], total_calls: 0, window_days: 30 } }))
    .mockResolvedValueOnce(Response.json({ ledger }))
    .mockResolvedValueOnce(Response.json({ ledger: { ...ledger, total_calls: 3 } }))
    .mockResolvedValueOnce(Response.json({ ledger: { ...ledger, window_days: 90 } }))
    .mockResolvedValueOnce(Response.json({ ledger }))
  vi.stubGlobal('fetch', fetcher)
  render(<MemoryRouter><UsageSettings /></MemoryRouter>)
  expect(await screen.findByText('No model calls recorded in this period.')).toBeTruthy()
  fireEvent.click(screen.getByText('7d'))
  expect(await screen.findByText('1 model call')).toBeTruthy()
  expect(screen.getByText('15 ms')).toBeTruthy()
  expect(screen.getByText('0')).toBeTruthy()
  expect(screen.getByText('Unavailable')).toBeTruthy()
  expect(screen.getByText('$0.000004')).toBeTruthy()
  const refresh = screen.getByRole('button', {name: 'Refresh'})
  fireEvent.click(refresh)
  expect(await screen.findByRole('alert')).toBeTruthy()
  expect(screen.queryByRole('table')).toBeNull()
  fireEvent.click(refresh)
  await waitFor(() => expect(fetcher).toHaveBeenCalledTimes(4))
  await waitFor(() => expect(refresh.hasAttribute('disabled')).toBe(false))
  expect(screen.getByRole('alert')).toBeTruthy()
  fireEvent.click(refresh)
  expect(await screen.findByText('1 model call')).toBeTruthy()
  expect(fetcher).toHaveBeenLastCalledWith('/v1/models/telemetry?live=0&window_days=7', expect.anything())
})
