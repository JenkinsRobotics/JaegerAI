import { QueryClientProvider } from '@tanstack/react-query'
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'

import { queryClient } from '@/lib/query-client'

import { focus } from './activity'
import { AwakeDialog, WorkspaceSands } from './awake'
import { SceneControls } from './scene-settings'

afterEach(() => {
  cleanup()
  queryClient.clear()
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

const settings = {
  menu: true, desktop: false, workspace: true,
  menu_size: 60, menu_opacity: 10,
  desktop_size: 140, desktop_opacity: 70,
  workspace_size: 100, workspace_opacity: 40
}
const activity = { state: 'awake', first_wake: 12, running: 0, queued: 0, approvals: 0, pause_reason: null, assignments: [] }

describe('Sands of Time', () => {
  it('changes exactly the selected scene setting, including while the surface is off', () => {
    const save = vi.fn()
    const choices = { size: [60, 100, 140], opacity: [10, 40, 70] }
    render(<SceneControls choices={choices} save={save} settings={settings} />)
    expect(screen.getAllByRole('checkbox')).toHaveLength(3)
    expect(screen.getAllByRole('combobox')).toHaveLength(6)
    fireEvent.change(screen.getByLabelText('Floating desktop scene opacity'), { target: { value: '40' } })
    fireEvent.change(screen.getByLabelText('Workspace background size'), { target: { value: '140' } })
    fireEvent.click(screen.getByLabelText('Menu bar scene'))
    expect(save.mock.calls).toEqual([[{ desktop_opacity: 40 }], [{ workspace_size: 140 }], [{ menu: false }]])
  })

  it('mounts only after first wake on the local workspace and removes the canvas when hidden', async () => {
    vi.stubGlobal('__JAEGER_WORKBENCH__', true)
    vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue(null)
    const key = ['jaeger', 'awake']
    queryClient.setQueryData(key, { ...activity, first_wake: null, settings })
    const { container, rerender } = render(<WorkspaceSands connectionId="local" />)
    expect(container.querySelector('canvas')).toBeNull()
    queryClient.setQueryData(key, { ...activity, settings })
    rerender(<WorkspaceSands connectionId="remote" />)
    expect(container.querySelector('canvas')).toBeNull()
    rerender(<WorkspaceSands connectionId="local" />)
    const layer = container.querySelector('canvas')?.parentElement
    expect(layer?.style.opacity).toBe('0.4')
    expect(layer?.style.width).toBe('34%')
    expect(layer?.style.maxWidth).toBe('300px')
    queryClient.setQueryData(key, { ...activity, settings: { ...settings, workspace: false } })
    await waitFor(() => expect(container.querySelector('canvas')).toBeNull())
  })

  it('acknowledges the native dashboard with an existing session and the same journal', async () => {
    const fetch = vi.fn(async (path: string) => {
      if (path.endsWith('/journal')) return Response.json({ entries: [] })
      if (path.endsWith('subagents?view=workbench')) return Response.json({ subagents: [] })
      if (path.endsWith('/menu')) return Response.json({
        ...activity, running: 1, assignments: [{ session_id: 's/first', state: 'working' }]
      })
      return Response.json({ ...activity, settings, lifetime_s: 10 })
    })
    vi.stubGlobal('fetch', fetch)
    const { container } = render(<QueryClientProvider client={queryClient}><AwakeDialog /></QueryClientProvider>)
    const dialog = container.querySelector('dialog')!
    dialog.showModal = () => { dialog.open = true }
    act(() => { expect(window.dispatchEvent(new Event('jaeger:activity', { cancelable: true }))).toBe(false) })
    // A close event from the previous panel can arrive after the menu reopens it.
    fireEvent(dialog, new Event('close'))
    expect(await screen.findByText('Current focus')).toBeTruthy()
    expect(screen.getByRole('link').getAttribute('href')).toBe('#/s%2Ffirst?profile=default')
    expect(screen.getByText('Journal')).toBeTruthy()
    fireEvent.click(screen.getByText('Settings'))
    expect(screen.getByText('Default · Recommended')).toBeTruthy()
    expect(screen.queryByText('Current focus')).toBeNull()
    expect(fetch.mock.calls.map(([path]) => path).sort()).toEqual([
      '/v1/autonomy/subagents?view=workbench', '/v1/awake', '/v1/awake/journal', '/v1/desktop/menu'
    ])
  })

  it('prioritizes safety and decisions without inventing personal activity', () => {
    expect(focus({ ...activity, running: 1, pause_reason: 'emergency_stop' })).toContain('Emergency stop')
    expect(focus({ ...activity, running: 1, approvals: 1 })).toContain('decision')
    expect(focus({ ...activity, running: 1 })).toContain('priority')
    expect(focus({ ...activity, queued: 1 })).toContain('queued')
    expect(focus(activity)).toContain('No background work proposed')
    expect(focus({ ...activity, state: 'asleep' })).toContain('Asleep')
  })
})
