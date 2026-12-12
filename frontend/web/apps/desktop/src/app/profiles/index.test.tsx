import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { type ReactNode } from 'react'
import { MemoryRouter } from 'react-router'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import type * as GatewayApi from '@/hermes'
import { deleteProfile, getProfileSoul, updateProfileSoul } from '@/hermes'
import { en } from '@/i18n/en'
import type * as FleetRoster from '@/store/fleet-roster'
import type * as Gateway from '@/store/gateway'
import { retireLocalProfileGateways } from '@/store/gateway'
import type * as Profile from '@/store/profile'
import { $activeGatewayProfile, selectProfile, setActiveProfile } from '@/store/profile'

import { agentDirectoryCopy } from '../agent-settings/directory-copy'
import { AgentGeneralSettings, AgentInstructionsSettings } from '../agent-settings/settings-general'
import type * as SidebarAgents from '../chat/sidebar/use-simplified-agents'

import { ProfilesView } from './index'

// ProfilesView now opens the directory. The per-agent editors and deletion
// confirmation live under Settings, scoped to the selected machine and profile.
const owner = { connectionId: 'local', profile: 'work' }
const primary = { connectionId: 'local', profile: 'default' }
const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })

vi.mock('@/components/chat/code-editor', () => ({
  CodeEditor: ({ initialValue, onChange }: { initialValue: string; onChange: (value: string) => void }) => (
    <textarea aria-label="SOUL.md" defaultValue={initialValue} onChange={event => onChange(event.target.value)} />
  )
}))

vi.mock('@/hermes', async original => ({
  ...(await original<typeof GatewayApi>()),
  deleteProfile: vi.fn(async () => ({ ok: true, path: '/local/work' })),
  getProfiles: vi.fn(async () => ({
    profiles: ['default', 'work'].map(name => ({ name, path: '/local/' + name, is_default: name === 'default' }))
  })),
  getProfileSoul: vi.fn(async () => ({ content: '', exists: true })),
  updateProfileSoul: vi.fn(async () => ({ ok: true }))
}))
vi.mock('@/store/gateway', async original => ({
  ...(await original<typeof Gateway>()),
  activeGatewayConnectionId: () => 'local',
  retireLocalProfileGateways: vi.fn()
}))
vi.mock('@/store/profile', async original => ({
  ...(await original<typeof Profile>()),
  refreshProfiles: vi.fn(async () => []),
  selectProfile: vi.fn(),
  setActiveProfile: vi.fn()
}))
vi.mock('@/store/fleet-roster', async original => ({
  ...(await original<typeof FleetRoster>()),
  refreshFleetRoster: vi.fn(async () => undefined)
}))
vi.mock('../chat/sidebar/use-fleet-roster', () => ({ useFleetRoster: () => {} }))
vi.mock('../chat/sidebar/simplified-bot-chat-row', () => ({ useBotModeLoaded: () => false }))
vi.mock('../chat/sidebar/use-simplified-agents', async original => ({
  ...(await original<typeof SidebarAgents>()),
  useSimplifiedAgents: () => ({ owner: 'local', agents: [{ ...owner, id: 'work', label: 'Work' }] })
}))

function Host({ children }: { children: ReactNode }) {
  return <QueryClientProvider client={queryClient}><MemoryRouter>{children}</MemoryRouter></QueryClientProvider>
}

beforeEach(() => $activeGatewayProfile.set('default'))
afterEach(() => {
  cleanup()
  queryClient.clear()
  $activeGatewayProfile.set('default')
  vi.clearAllMocks()
})

describe('ProfilesView and the agent settings it opens', () => {
  it('shows missing-file guidance until a successful save, separately from empty files and read errors', async () => {
    vi.mocked(getProfileSoul).mockResolvedValueOnce({ content: '', exists: false })
    vi.mocked(updateProfileSoul).mockRejectedValueOnce(new Error('Read-only profile'))
    const { rerender } = render(<AgentInstructionsSettings key="first" owner={primary} />, { wrapper: Host })

    const missing = en.profiles.soulMissing
    expect(await screen.findByText(missing)).toBeTruthy()
    fireEvent.change(screen.getByLabelText('SOUL.md'), { target: { value: '# My instructions' } })
    const save = screen.getByRole('button', { name: en.profiles.saveSoul })
    fireEvent.click(save)
    expect(await screen.findByText('Read-only profile')).toBeTruthy()
    expect(screen.getByText(missing)).toBeTruthy()
    fireEvent.click(save)
    await waitFor(() => expect(screen.queryByText(missing)).toBeNull())
    expect(updateProfileSoul).toHaveBeenLastCalledWith('default', '# My instructions', primary)

    rerender(<AgentInstructionsSettings key="other" owner={owner} />)
    expect(await screen.findByLabelText('SOUL.md')).toBeTruthy()
    expect(getProfileSoul).toHaveBeenLastCalledWith('work', owner)
    expect(screen.queryByText(missing)).toBeNull()

    vi.mocked(getProfileSoul).mockRejectedValueOnce(new Error('Could not read SOUL.md'))
    rerender(<AgentInstructionsSettings key="returned" owner={primary} />)
    expect(await screen.findByText('Could not read SOUL.md')).toBeTruthy()
    expect(screen.queryByText(missing)).toBeNull()
  })

  it('opens the shared create dialog with the optional SOUL.md field from the directory', async () => {
    render(<ProfilesView onClose={vi.fn()} />, { wrapper: Host })
    fireEvent.click(await screen.findByRole('button', { name: agentDirectoryCopy('en').createAgent }))
    const dialog = await screen.findByRole('dialog', { name: en.profiles.newProfile })
    expect(within(dialog).getByLabelText(/SOUL\.md/i).tagName).toBe('TEXTAREA')
  })

  it.each(['work', 'default'])('retires before deletion and re-homes only the affected profile (active=%s)', async active => {
    $activeGatewayProfile.set(active)
    render(<AgentGeneralSettings owner={owner} onProfileRenamed={vi.fn()} />, { wrapper: Host })
    fireEvent.click(await screen.findByRole('button', { name: 'Delete agent' }))
    const dialog = await screen.findByRole('dialog')
    fireEvent.click(within(dialog).getByRole('button', { name: 'Delete agent' }))

    await waitFor(() => expect(deleteProfile).toHaveBeenCalledWith('work', owner))
    expect(retireLocalProfileGateways).toHaveBeenCalledWith('work')
    expect(vi.mocked(retireLocalProfileGateways).mock.invocationCallOrder[0]).toBeLessThan(
      vi.mocked(deleteProfile).mock.invocationCallOrder[0]
    )
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
    if (active === 'work') {
      expect(selectProfile).toHaveBeenCalledWith('default')
      expect(setActiveProfile).toHaveBeenCalledWith('default')
    } else {
      expect(selectProfile).not.toHaveBeenCalled()
      expect(setActiveProfile).not.toHaveBeenCalled()
    }
  })
})
