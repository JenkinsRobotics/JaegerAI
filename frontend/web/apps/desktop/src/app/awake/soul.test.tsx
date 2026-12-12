import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'

import { queryClient } from '@/lib/query-client'

import { Journal } from './journal'
import { SetupPreferences } from './preferences'

afterEach(() => {
  cleanup()
  queryClient.clear()
  vi.unstubAllGlobals()
})

it('shows selected style separately, reviews the source and recomputes after correction, undo, pin and removal', async () => {
  let rating = 'confirmed'
  let pinned = false
  let present = true
  const writes: string[] = []
  vi.stubGlobal('fetch', async (path: string, init: RequestInit) => {
    if (path === '/v1/identity/start') return Response.json({ mode: 'custom', traits: ['Patient'], choices: ['Patient'] })
    const link = { request_id: 'r1', session_id: 's1', assessment: rating, recorded_at: 1000, updated_at: 1000,
      ...(pinned ? { pinned: true } : {}) }
    if (path === '/v1/awake/soul') return Response.json({
      enabled: true, window_days: 90, traits: present ? [{
        key: 'checks_results', state: rating === 'incorrect' ? 'disputed' : 'learned',
        observations: 2, challenges: Number(rating === 'incorrect'), confirmed_chats: 2,
        latest_evidence: 1000, sources: [{ ...link, pinned, content: 'not-for-display' }]
      }] : []
    })
    expect(path).toBe('/v1/awake/journal')
    const command = JSON.parse(String(init.body ?? '{}'))
    if (command.action && command.action !== 'search') {
      expect(command.link).toEqual(link)
      writes.push(command.action)
      if (command.action === 'pin') pinned = true
      if (command.action === 'assess') rating = command.assessment
      if (command.action === 'remove') present = false
      return Response.json({ ok: true })
    }
    return Response.json({ entries: present ? [{ ...link, link, outcome: 'verified', observation: 'Checked' }] : [] })
  })
  render(<Journal enabled soulEnabled />)
  fireEvent.click(screen.getByText('Soul'))
  expect(await screen.findByText(/Starting style · Patient/)).toBeTruthy()
  expect(await screen.findByText('Learned')).toBeTruthy()
  expect(document.body.textContent).not.toContain('not-for-display')
  fireEvent.click(screen.getByRole('button', { name: /Review run r1/ }))
  expect(screen.getByRole<HTMLInputElement>('searchbox').value).toBe('r1')
  fireEvent.change(await screen.findByLabelText('Your assessment'), { target: { value: 'incorrect' } })
  expect(await screen.findByText('Disputed')).toBeTruthy()
  fireEvent.click(screen.getByText('Undo assessment'))
  expect(await screen.findByText('Learned')).toBeTruthy()
  fireEvent.click(await screen.findByText('Pin evidence'))
  expect(await screen.findByText('Unpin evidence')).toBeTruthy()
  fireEvent.click(screen.getByText('Remove link'))
  fireEvent.click(screen.getByText('Confirm removal'))
  expect(await screen.findByText(/No supported patterns/)).toBeTruthy()
  expect(screen.queryByText('Learned')).toBeNull()
  expect(writes).toEqual(['assess', 'assess', 'pin', 'remove'])
})

it.each([
  ['Show patterns from journal evidence in Soul', 'soul_learning', true],
  ['Recall saved facts and shared lessons in chat', 'chat_recall', false],
  ['Reflect after owner chat turns', 'turn_reflection', false]
] as const)('changes only %s', async (label, key, value) => {
  const writes: unknown[] = []
  vi.stubGlobal('fetch', async (_path: string, init: RequestInit) => {
    if (init.method === 'POST') writes.push(JSON.parse(String(init.body)).settings)
    return Response.json({ revision: 1, custom: true, settings: {
      journal_work: false, chat_recall: true, turn_reflection: true, soul_learning: false
    } })
  })
  render(<SetupPreferences />)
  fireEvent.click(await screen.findByLabelText(label))
  await waitFor(() => expect(writes).toEqual([{ [key]: value }]))
})

it('discards an in-flight projection after the owner turns Soul off', async () => {
  let deliver!: (response: Response) => void
  const pending = new Promise<Response>(resolve => { deliver = resolve })
  const request = vi.fn(async (path: string) => {
    if (path === '/v1/identity/start') return Response.json({ mode: 'blank', traits: [], choices: [] })
    if (path === '/v1/awake/soul') return pending
    return Response.json({ entries: [] })
  })
  vi.stubGlobal('fetch', request)
  const view = render(<Journal enabled soulEnabled />)
  fireEvent.click(screen.getByText('Soul'))
  expect(await screen.findByText('Checking linked runs…')).toBeTruthy()
  await waitFor(() => expect(request.mock.calls.some(([url]) => url === '/v1/awake/soul')).toBe(true))
  view.rerender(<Journal enabled soulEnabled={false} />)
  deliver(Response.json({ enabled: true, window_days: 90, traits: [] }))
  expect(await screen.findByText(/Patterns are off/)).toBeTruthy()
  await new Promise(resolve => setTimeout(resolve, 0))
  expect(screen.queryByText(/No supported patterns/)).toBeNull()
})
