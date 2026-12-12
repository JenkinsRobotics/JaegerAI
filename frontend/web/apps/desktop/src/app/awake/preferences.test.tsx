import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'

import { queryClient } from '@/lib/query-client'

import { SetupPreferences } from './preferences'

const recommended = { menu: true, workspace: true, motion: true, desktop: false, journal_work: false }
const defaults = { revision: 2, custom: false, settings: recommended, recommendation: recommended }
const saved = { ...recommended, desktop: true, journal_work: true }

afterEach(() => {
  cleanup()
  queryClient.clear()
  vi.unstubAllGlobals()
})

it('requires explicit restore before reactivating saved journal choices and never wakes during setup', async () => {
  const writes: { revision: number; action: string }[] = []
  vi.stubGlobal('fetch', async (path: string, init: RequestInit) => {
    expect(path).toBe('/v1/awake')
    if (init.method === 'POST') writes.push(JSON.parse(String(init.body)))
    return Response.json(writes.length ? { ...defaults, revision: 3, settings: saved, custom: true }
      : { ...defaults, saved_custom: saved })
  })
  render(<SetupPreferences />)
  expect(await screen.findByText(/Saved Custom ·/)).toBeTruthy()
  fireEvent.click(screen.getByText('Custom'))
  fireEvent.click(screen.getByText('Cancel'))
  expect(writes).toEqual([])
  fireEvent.click(screen.getByText('Custom'))
  fireEvent.click(screen.getByText('Restore Custom'))
  const checkbox = await screen.findByLabelText<HTMLInputElement>('Link finished runs to the journal')
  expect(checkbox.checked).toBe(true)
  expect(writes).toEqual([expect.objectContaining({ revision: 2, action: 'custom' })])
})

it('refreshes the effective choices after a stale change without silently retrying it', async () => {
  let writes = 0
  vi.stubGlobal('fetch', async (_path: string, init: RequestInit) => {
    if (init.method === 'POST') {
      writes++
      return Response.json({ error: 'Another surface changed Awake.' }, { status: 409 })
    }
    return Response.json(writes ? { ...defaults, revision: 3, custom: true, settings: saved } : defaults)
  })
  render(<SetupPreferences />)
  fireEvent.click(await screen.findByText('Custom'))
  expect((await screen.findByRole('alert')).textContent).toContain('Another surface')
  expect(screen.getByText(/Changed from Default/).textContent).toContain('desktop')
  expect(writes).toBe(1)
})

it('keeps profile changes separate from Awake and saves only selected traits after confirmation', async () => {
  const writes: unknown[] = []
  vi.stubGlobal('fetch', async (path: string, init: RequestInit) => {
    if (path === '/v1/awake') return Response.json(defaults)
    expect(path).toBe('/v1/identity/start')
    if (init.method === 'PUT') writes.push(JSON.parse(String(init.body)))
    return Response.json({ mode: writes.length ? 'custom' : 'instincts', updated_at: writes.length ? 8 : 7,
      traits: writes.length ? ['Patient'] : [], choices: ['Patient', 'Curious'] })
  })
  render(<SetupPreferences />)
  fireEvent.click(await screen.findByText('Choose a starting style'))
  const style = await screen.findByRole('combobox', { name: 'Conversation style' })
  expect(screen.getAllByRole('option')).toHaveLength(4)
  fireEvent.change(style, { target: { value: 'custom' } })
  fireEvent.click(screen.getByLabelText('Patient'))
  expect(writes).toEqual([])
  fireEvent.click(screen.getByText('Save style'))
  await waitFor(() => expect(screen.getByRole('status').textContent).toContain('Saved'))
  expect(writes).toEqual([{ mode: 'custom', updated_at: 7, traits: ['Patient'] }])
})

it.each([
  ['Intelligence profile', 'continuous', { intelligence: 'continuous' }],
  ['Personal activity', 'goals', { idle_activity: 'goals' }],
  ['Checks per hour', '0', { checks_per_hour: 0 }],
  ['Pause personal activity', '', { background_paused: true }]
] as const)('saves only the changed %s and makes a stopped engine visible', async (name, value, patch) => {
  const writes: unknown[] = []
  vi.stubGlobal('fetch', async (_path: string, init: RequestInit) => {
    if (init.method === 'POST') writes.push(JSON.parse(String(init.body)))
    return Response.json({ ...defaults, custom: true, engine_running: false, settings: {
      ...saved, intelligence: 'power_saving', idle_activity: 'reflect', checks_per_hour: 4, background_paused: false
    } })
  })
  render(<SetupPreferences />)
  const input = await screen.findByLabelText(name)
  expect(screen.getByText(/Background worker is off/)).toBeTruthy()
  if (value) fireEvent.change(input, { target: { value } })
  else fireEvent.click(input)
  await waitFor(() => expect(writes).toEqual([expect.objectContaining({
    action: 'configure', settings: patch, revision: 2
  })]))
})

it('requires opt-in for adapting the one-minute review and shows the current decision', async () => {
  const writes: unknown[] = []
  vi.stubGlobal('fetch', async (_path: string, init: RequestInit) => {
    if (init.method === 'POST') writes.push(JSON.parse(String(init.body)))
    return Response.json({ ...defaults, custom: true,
      review_timing: { baseline_s: 60, effective_s: 120, reason: 'quiet', evaluated_at: 10 },
      settings: { ...saved, intelligence: 'continuous', idle_activity: 'reflect', checks_per_hour: 30,
        max_review_minutes: writes.length ? 2 : 0, background_paused: false } })
  })
  render(<SetupPreferences />)
  const select = await screen.findByLabelText<HTMLSelectElement>('Adapt the review interval')
  expect(select.value).toBe('0')
  fireEvent.change(select, { target: { value: '2' } })
  await waitFor(() => expect(writes).toEqual([expect.objectContaining({
    action: 'configure', settings: { max_review_minutes: 2 }, revision: 2
  })]))
  expect(screen.getByText(/60s default · 120s now/)).toBeTruthy()
})
