import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'

import { queryClient } from '@/lib/query-client'
import { listenForMenuActions } from '@/app/contrib/hooks/mac-menu'

import { Workers } from './workers'

afterEach(() => {
  cleanup()
  queryClient.clear()
  vi.unstubAllGlobals()
})

const row = {
  agent_id: 'sub_dev_1', role: 'coder', status: 'running', started_at: 123.5, control_revision: 4,
  title: 'Update the project', project: 'Sample', read_only: false, direct_session: 'sess_bot_coder',
  origin_session: 'main', progress: [{event: 'tool.result', tool: 'read_file', ok: true, result: 'secret'}]
}

it('keeps drafts and controls scoped to one worker and waits for acknowledgement', async () => {
  const posts: unknown[] = []
  let state = ''
  const endpoint = '/v1/autonomy/subagents'
  vi.stubGlobal('fetch', async (url: string, init: RequestInit) => {
    if (init.method === 'POST') {
      posts.push([url, JSON.parse(String(init.body))])
      if (posts.length === 1) return Response.json({error: 'Worker changed'}, {status: 409})
      state = posts.length === 2 ? 'pending' : 'stop_requested'
      return Response.json({ok: true, state, control_revision: posts.length + 3})
    }
    expect(url).toBe(endpoint + '?view=workbench')
    return Response.json({subagents: [
      {...row, control_state: state, control_revision: state ? 5 : 4,
        status: state === 'stop_requested' ? 'cancelled' : 'running'},
      {...row, agent_id: 'sub_verify_2', role: 'reviewer', direct_session: undefined}
    ]})
  })
  render(<Workers />)
  const worker = within(await screen.findByRole('article', {name: 'coder'}))
  const reviewer = within(screen.getByRole('article', {name: 'reviewer'}))
  expect(worker.getByText(/read_file/)).toBeTruthy()
  expect(document.body.textContent).not.toContain('secret')
  expect(worker.getByText('Direct chat').getAttribute('href')).toBe('#/sess_bot_coder?profile=default')
  const open = vi.fn()
  const stop = listenForMenuActions({ local: () => true, newChat: () => null, open })
  try {
    fireEvent.click(worker.getByText('Direct chat'))
    fireEvent.click(worker.getByText('Original chat'))
    expect(open.mock.calls).toEqual([['sess_bot_coder'], ['main']])
  } finally {
    stop()
  }
  expect(reviewer.queryByText('Direct chat')).toBeNull()
  const input = worker.getByRole<HTMLInputElement>('textbox')
  fireEvent.change(input, {target:{value:'Check the tests'}})
  fireEvent.click(worker.getByText('Steer'))
  expect(await worker.findByText(/Worker changed/)).toBeTruthy()
  expect(input.value).toBe('Check the tests')
  expect(reviewer.getByRole<HTMLInputElement>('textbox').value).toBe('')
  fireEvent.click(worker.getByText('Steer'))
  expect(await worker.findByText(/Waiting for the worker/)).toBeTruthy()
  expect(posts[1]).toEqual([endpoint + '/sub_dev_1/message', {
    started_at: 123.5, control_revision: 4, kind: 'steer', message: 'Check the tests'
  }])
  state = 'applied'
  await queryClient.invalidateQueries({queryKey:['jaeger','awake']})
  expect(await worker.findByText(/picked up/)).toBeTruthy()
  fireEvent.click(worker.getByText('Stop'))
  await waitFor(() => expect(posts[2]).toEqual([endpoint + '/sub_dev_1/message', {
    started_at: 123.5, control_revision: 5, kind: 'abort', message: ''
  }]))
  expect(await worker.findByText('Stopping')).toBeTruthy()
  expect(worker.queryByRole('textbox')).toBeNull()
  expect(reviewer.getByRole('textbox')).toBeTruthy()
})
