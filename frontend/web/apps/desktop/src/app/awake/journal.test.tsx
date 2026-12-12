import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'

import { downloadTextFile } from '@/lib/download-text'

import { Journal } from './journal'

vi.mock('@/lib/download-text', () => ({ downloadTextFile: vi.fn() }))

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
  vi.clearAllMocks()
})

const link = { request_id: 'request-1', session_id: 's/1', assessment: null, recorded_at: 1000, updated_at: 1000 }
const entry = {
  ...link, link, outcome: 'verified', observation: 'Checks: 2', reflection: 'The final check passed.',
  proposal: 'Run the same check again.', content: 'private', reasoning: 'private'
}
const url = '/v1/awake/journal'

it('searches beyond the latest runs without putting search text into the URL, then opens the source chat', async () => {
  const fetch = vi.fn(async (_path: string, init: RequestInit) => {
    const query = JSON.parse(String(init.body ?? '{}'))
    return Response.json(query.q ? { entries: [entry], has_more: false } : { entries: [], has_more: false })
  })
  vi.stubGlobal('fetch', fetch)
  render(<Journal enabled />)
  fireEvent.change(screen.getByRole('searchbox'), { target: { value: 'verified' } })
  fireEvent.change(screen.getByLabelText('Journal date'), { target: { value: '2026-02-03' } })
  fireEvent.click(screen.getByRole('button', { name: 'Search journal' }))
  expect(await screen.findByText('Verified at the time')).toBeTruthy()
  const [path, init] = fetch.mock.calls.at(-1)!
  expect(path).toEqual(url)
  expect(JSON.parse(String(init.body))).toEqual({
    action: 'search', q: 'verified', since: +new Date(2026, 1, 3) / 1000, until: +new Date(2026, 1, 4) / 1000, offset: 0
  })
  expect(screen.getByRole('link').getAttribute('href')).toBe('#/s%2F1?profile=default')
  expect(document.querySelector('time')?.dateTime).toEqual(new Date(1000000).toISOString())
  expect(document.body.textContent).not.toContain('private')
  expect(document.body.textContent).toContain(entry.proposal)
})

it('exports only a receipt link, rates the outcome separately and confirms unlinking', async () => {
  let current = [entry]
  const commands: unknown[] = []
  const fetch = vi.fn(async (_path: string, init: RequestInit) => {
    if (init.method === 'GET') return Response.json({ entries: current, has_more: false })
    const command = JSON.parse(String(init.body))
    commands.push(command)
    if (command.action === 'remove') current = []
    return Response.json({ ok: true })
  })
  vi.stubGlobal('fetch', fetch)
  render(<Journal enabled />)
  fireEvent.click(await screen.findByText('Export link'))
  expect(downloadTextFile).toHaveBeenCalledWith(expect.any(String), JSON.stringify(link), 'application/json')
  fireEvent.change(screen.getByLabelText('Your assessment'), { target: { value: 'incorrect' } })
  await waitFor(() => expect(fetch).toHaveBeenCalledTimes(3))
  expect(commands).toEqual([{ action: 'assess', link, assessment: 'incorrect' }])
  expect(await screen.findByText('Verified at the time')).toBeTruthy()
  fireEvent.click(screen.getByText('Remove link'))
  expect(commands).toHaveLength(1)
  fireEvent.click(screen.getByText('Confirm removal'))
  await waitFor(() => expect(screen.queryByRole('link')).toBeNull())
  expect(commands.at(-1)).toEqual({ action: 'remove', link })
  expect(await screen.findByText(/No linked runs/)).toBeTruthy()
})

it('clears stale rows after an unavailable Gateway and disables restore without current consent', async () => {
  const fetch = vi.fn().mockResolvedValueOnce(Response.json({ entries: [entry] }))
    .mockResolvedValueOnce(Response.json({}, { status: 403 }))
  vi.stubGlobal('fetch', fetch)
  render(<Journal enabled={false} />)
  expect(await screen.findByText('Verified at the time')).toBeTruthy()
  expect(screen.queryByLabelText('Restore journal link')).toBeNull()
  fireEvent.click(screen.getByRole('button', { name: 'Search journal' }))
  expect(await screen.findByRole('alert')).toBeTruthy()
  expect(screen.queryByRole('link')).toBeNull()
})

it('requires confirmation to restore and strips unrecognized file fields', async () => {
  const fetch = vi.fn(async (_path: string, init: RequestInit) =>
    init.method === 'POST' ? Response.json({ ok: true }) : Response.json({ entries: [] }))
  vi.stubGlobal('fetch', fetch)
  render(<Journal enabled />)
  const file = { size: 100, text: async () => JSON.stringify({ ...link, content: 'private' }) }
  fireEvent.change(screen.getByLabelText('Restore journal link'), { target: { files: [file] } })
  const confirm = await screen.findByRole('button', { name: 'Restore run request-1' })
  expect(fetch).toHaveBeenCalledTimes(1)
  fireEvent.click(confirm)
  expect(await screen.findByText('Journal link restored.')).toBeTruthy()
  expect(JSON.parse(String(fetch.mock.calls[1]![1].body))).toEqual({ action: 'restore', link })
})

it('ignores an earlier page that arrives after an empty result', async () => {
  let release!: (response: Response) => void
  const stale = new Promise<Response>(resolve => { release = resolve })
  const fetch = vi.fn().mockReturnValueOnce(stale).mockResolvedValueOnce(Response.json({ entries: [] }))
  vi.stubGlobal('fetch', fetch)
  render(<Journal enabled />)
  fireEvent.change(screen.getByRole('searchbox'), { target: { value: 'attempt' } })
  fireEvent.click(screen.getByRole('button', { name: 'Search journal' }))
  expect(await screen.findByText(/No linked runs/)).toBeTruthy()
  release(Response.json({ entries: [entry] }))
  await new Promise(resolve => setTimeout(resolve, 0))
  expect(screen.queryByRole('link')).toBeNull()
})
