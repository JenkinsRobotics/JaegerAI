// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'

import type { GatewayApi } from '@/lib/workbench-backend'
import { WorkbenchChat } from '@/lib/workbench-chat'
import { OfflineSetting } from './offline-setting'

afterEach(() => {
  cleanup()
  localStorage.clear()
  vi.restoreAllMocks()
})

function localChat() {
  const chat = new WorkbenchChat(WebSocket, vi.fn() as GatewayApi, vi.fn(), vi.fn())
  const request = vi.spyOn(chat.gateway, 'request').mockResolvedValue({ admitted: true } as never)
  const send = () => chat.rpc('prompt.submit', { session_id: 's', text: 'Start a local server.', model: 'local' })
  return { request, send }
}

it('persists a local preference and applies it independently to each new submission', async () => {
  const { request, send } = localChat()
  const first = render(<OfflineSetting />)
  const control = () => screen.getByRole('checkbox', { name: 'Offline only' }) as HTMLInputElement
  expect(control().checked).toBe(false)
  await send()
  expect(request.mock.calls[0][1]).not.toHaveProperty('offline_only')
  fireEvent.click(control())
  first.unmount()
  render(<OfflineSetting />)
  expect(control().checked).toBe(true)
  await send()
  expect(request.mock.calls[1][1]).toMatchObject({ offline_only: true, model: 'local' })
  fireEvent.click(control())
  await send()
  expect(request.mock.calls[2][1]).not.toHaveProperty('offline_only')
})

it('keeps the previous setting if a change fails and blocks sending on unreadable storage', async () => {
  const { request, send } = localChat()
  render(<OfflineSetting />)
  const checkbox = screen.getByRole('checkbox') as HTMLInputElement
  fireEvent.click(checkbox)
  vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => { throw new Error('quota') })
  fireEvent.click(checkbox)
  expect(checkbox.checked).toBe(true)
  expect(screen.getByRole('alert').textContent).toContain('Could not save')
  vi.spyOn(Storage.prototype, 'getItem').mockImplementation(() => { throw new Error('denied') })
  await expect(send()).rejects.toThrow()
  expect(request).not.toHaveBeenCalled()
})
