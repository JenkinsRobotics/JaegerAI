import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { LearningSharing } from './learning-sharing'

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

it('reads only after an explicit review, shares one entry and can revoke it', async () => {
  const fetcher = vi.fn(async (_path: string, init: RequestInit) => Response.json(init.method === 'PATCH'
    ? { entry_id: 'one', ...JSON.parse(String(init.body)) }
    : { entries: [{ entry_id: 'one', content: 'Example only', share_across_projects: false }], has_more: false }))
  vi.stubGlobal('fetch', fetcher)
  render(<LearningSharing />)
  expect(fetcher).not.toHaveBeenCalled()
  fireEvent.click(screen.getByText('Review learning entries'))
  fireEvent.click(await screen.findByText('Share across projects'))
  fireEvent.click(await screen.findByText('Stop sharing'))
  await screen.findByText('Share across projects')
  expect(fetcher.mock.calls.slice(1).map(([path, init]) => [path, JSON.parse(String(init.body))])).toEqual([
    ['/v1/memory/learning/one', { share_across_projects: true }],
    ['/v1/memory/learning/one', { share_across_projects: false }]
  ])
  fireEvent.click(screen.getByText('Close review'))
  expect(screen.queryByText('Example only')).toBeNull()
})

it('does not show a sharing change when the Gateway rejects it', async () => {
  vi.stubGlobal('fetch', async (_: string, init: RequestInit) => init.method === 'PATCH'
    ? new Response('', { status: 403 })
    : Response.json({ entries: [{ entry_id: 'two', content: 'Keep private', share_across_projects: false }], has_more: false }))
  render(<LearningSharing />)
  fireEvent.click(screen.getByText('Review learning entries'))
  fireEvent.click(await screen.findByText('Share across projects'))
  expect(await screen.findByText(/Could not confirm/)).toBeTruthy()
  expect(screen.queryByText('Stop sharing')).toBeNull()
})
