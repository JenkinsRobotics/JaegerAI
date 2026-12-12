import { cleanup, render, screen } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'

import { queryClient } from '@/lib/query-client'
import { LocalDiagnostics } from './local-system'

afterEach(() => {
  cleanup()
  queryClient.clear()
  vi.unstubAllGlobals()
})

it('shows actual diagnostics and distinguishes an absent learning store from zero facts', async () => {
  const api = vi.fn(async (path: string) => Response.json(path === '/v1/diagnostics'
    ? { ok: true, pid: 7865, model: "test-model", pending_approvals: 2, uptime_s: 137, sessions_count: 7 }
    : { facts: 0, learning: null }))
  vi.stubGlobal('fetch', api)
  render(<LocalDiagnostics />)
  expect(await screen.findByText(/7865/)).toBeTruthy()
  expect(await screen.findByText('0')).toBeTruthy()
  expect(screen.getByText('Unavailable')).toBeTruthy()
  expect(screen.getByText(/skill curator/i)).toBeTruthy()
  expect(api.mock.calls.map(([path]) => path).sort()).toEqual(['/v1/diagnostics', '/v1/memory/summary'])
})

it('keeps a failed diagnostic check inline while memory counts remain available', async () => {
  vi.stubGlobal('fetch', async (path: string) => path === '/v1/diagnostics'
    ? new Response('', { status: 503 }) : Response.json({ facts: 17, learning: 8 }))
  render(<LocalDiagnostics />)
  expect(await screen.findByText(/Diagnostics unavailable/)).toBeTruthy()
  expect(await screen.findByText('17')).toBeTruthy()
})
