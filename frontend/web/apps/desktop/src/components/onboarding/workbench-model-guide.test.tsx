import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'

import { WorkbenchModelGuide } from './workbench-model-guide'

afterEach(cleanup)

it('refreshes an empty catalog and waits for an explicit check before showing the first reply', async () => {
  const request = vi.fn()
    .mockResolvedValueOnce({ models: [] })
    .mockResolvedValueOnce({ models: [
      { id: 'qwen:9b', is_cloud: false },
      { id: 'openai:fixture', is_cloud: true }
    ] })
    .mockRejectedValueOnce(new Error('The provider served a different model.'))
    .mockResolvedValueOnce({ model: 'openai:fixture', reply: 'OK from fixture' })
  const finish = vi.fn().mockResolvedValue(true)
  render(<WorkbenchModelGuide request={request} finish={finish} suspend={vi.fn()} />)
  expect(await screen.findByText(/No chat models/)).toBeTruthy()
  fireEvent.click(screen.getByRole('button', { name: 'Refresh' }))
  const picker = await screen.findByRole('combobox')
  fireEvent.change(picker, { target: { value: 'openai:fixture' } })
  expect(screen.getByText(/charges/i)).toBeTruthy()
  expect(request).toHaveBeenCalledTimes(2)
  fireEvent.click(screen.getByRole('button', { name: 'Verify and use model' }))
  expect((await screen.findByRole('alert')).textContent).toContain('different model')
  expect(finish).not.toHaveBeenCalled()
  fireEvent.click(screen.getByRole('button', { name: 'Verify and use model' }))
  expect(await screen.findByText('OK from fixture')).toBeTruthy()
  expect(request).toHaveBeenLastCalledWith('setup.verify_model', { model: 'openai:fixture' }, 60000)
  expect(screen.queryByRole('button', { name: 'Open chat' })).toBeNull()
  request.mockResolvedValueOnce({ first_wake: 101 })
  fireEvent.click(screen.getByRole('button', { name: 'Wake Up Jaeger' }))
  expect(request).toHaveBeenLastCalledWith('setup.wake', { model: 'openai:fixture' })
  await waitFor(() => expect(finish).toHaveBeenCalledOnce())
})

it('resumes pending setup without another model call and stays open after a declined wake', async () => {
  const request = vi.fn()
    .mockResolvedValueOnce({ models: [{ id: 'local' }], readyToWake: 'local' })
    .mockRejectedValueOnce(new Error('Refresh the current settings.'))
    .mockResolvedValueOnce({ first_wake: 102 })
  const finish = vi.fn()
  const suspend = vi.fn()
  render(<WorkbenchModelGuide request={request} finish={finish} suspend={suspend} />)
  const wake = await screen.findByRole('button', { name: 'Wake Up Jaeger' })
  fireEvent.keyDown(wake, { key: 'Escape' })
  expect(suspend).not.toHaveBeenCalled()
  expect(screen.queryByRole('button', { name: 'Later' })).toBeNull()
  fireEvent.click(wake)
  await screen.findByText('Refresh the current settings.')
  expect(finish).not.toHaveBeenCalled()
  fireEvent.click(wake)
  await waitFor(() => expect(finish).toHaveBeenCalledOnce())
  expect(request.mock.calls.map(row => row[0])).toEqual(['setup.models', 'setup.wake', 'setup.wake'])
})

it('preselects one recommended local model on discovery and refresh, without sending anything', async () => {
  const request = vi.fn()
    .mockResolvedValueOnce({ models: [
      { id: 'other', is_cloud: false }, { id: 'local', is_cloud: false, available: true, recommended: true }
    ] })
    .mockResolvedValueOnce({ models: [
      { id: 'next', is_cloud: false, recommended: true }, { id: 'other', is_cloud: false }
    ] })
  const finish = vi.fn()
  render(<WorkbenchModelGuide request={request} finish={finish} suspend={vi.fn()} />)
  const picker = await screen.findByRole<HTMLSelectElement>('combobox')
  expect(picker.value).toBe('local')
  expect(picker.selectedOptions[0].text).toBe('local (recommended)')
  expect(screen.getByTestId('setup-selected-model').textContent).toContain('Recommended local model')
  expect(screen.getByTestId('setup-selected-model').textContent).toContain('local')
  fireEvent.change(picker, { target: { value: 'other' } })
  expect(picker.value).toBe('other')
  expect(screen.getByTestId('setup-selected-model').textContent).not.toContain('Recommended local model')
  expect(request.mock.calls).toEqual([['setup.models']])
  fireEvent.click(screen.getByRole('button', { name: 'Refresh' }))
  const refreshed = await screen.findByRole<HTMLSelectElement>('combobox')
  expect(refreshed.value).toBe('next')
  expect(refreshed.selectedOptions[0].text).toBe('next (recommended)')
  expect(request.mock.calls).toEqual([['setup.models'], ['setup.models']])
  expect(finish).not.toHaveBeenCalled()
})

it.each([
  [{ id: 'normal', is_cloud: false }],
  [{ id: 'remote', is_cloud: true, recommended: true }],
  [{ id: 'unknown', recommended: true }],
  [{ id: 'missing', is_cloud: false, recommended: true, available: false }],
  [{ id: 'embedding', is_cloud: false, recommended: true, chat_capable: false }],
  [{ id: 'one', is_cloud: false, recommended: true }, { id: 'two', is_cloud: false, recommended: true }]
])('leaves the choice to the user for an unsuitable or ambiguous recommendation %#', async (...models) => {
  const request = vi.fn().mockResolvedValue({ models })
  render(<WorkbenchModelGuide request={request} finish={vi.fn()} suspend={vi.fn()} />)
  const picker = await screen.findByRole<HTMLSelectElement>('combobox')
  expect(picker.value).toBe('')
  expect(screen.queryByText(/recommended/)).toBeNull()
  expect(screen.getByRole<HTMLButtonElement>('button', { name: 'Verify and use model' }).disabled).toBe(true)
  expect(request.mock.calls).toEqual([['setup.models']])
})
