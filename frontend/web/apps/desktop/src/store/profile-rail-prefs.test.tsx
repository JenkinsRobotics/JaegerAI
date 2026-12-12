// @vitest-environment jsdom
// Loaded once at collection, outside every hook's budget: vi.resetModules() keeps each module's
// transformed code, so the fresh copy a test imports only re-evaluates it. Without this each
// host's hook pays the cold transform of the whole graph and times out on a loaded runner.
import '@/app/chat/sidebar/portal/portal-sidebar'
import '@/app/shell/hooks/use-statusbar-items'
import '@/components/pane-shell/tree/model'
import '@/components/pane-shell/tree/store'
import '@/components/ui/sidebar'
import '@/store/profile-rail-prefs'

import { act, cleanup, render, renderHook } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { afterAll, afterEach, beforeAll, describe, expect, it, vi } from 'vitest'

// Both hosts use the same new-chat agent picker. A retained rail preference must
// neither remove that picker nor add the old statusbar selector.
type SurfaceWindow = Window & { __JAEGER_UI_SURFACE__?: string }

const noop = () => {}

const noopAsync = async () => {}

afterEach(() => {
  cleanup()
  localStorage.clear()
})

async function importHost(webapp: boolean) {
  if (webapp) {
    ;(window as SurfaceWindow).__JAEGER_UI_SURFACE__ = 'webapp'
  }

  vi.resetModules()

  const [{ PortalSidebar }, { SidebarProvider }, { useStatusbarItems }, { group }, { $layoutTree }, prefs] =
    await Promise.all([
      import('@/app/chat/sidebar/portal/portal-sidebar'),
      import('@/components/ui/sidebar'),
      import('@/app/shell/hooks/use-statusbar-items'),
      import('@/components/pane-shell/tree/model'),
      import('@/components/pane-shell/tree/store'),
      import('@/store/profile-rail-prefs')
    ])

  const { $profiles } = await import('@/store/profile')
  $profiles.set([{ name: 'default', is_default: true }, { name: 'research', is_default: false }] as typeof $profiles.value)
  const { StableNavigateProvider } = await import('@/app/stable-navigate')
  const { RootTooltipProvider } = await import('@/components/ui/tooltip')
  const { $apiRequestScope } = await import('@/api/client')
  $apiRequestScope.set({ connectionId: 'alpha', profile: 'default' })

  return { $layoutTree, PortalSidebar, group, prefs, RootTooltipProvider, SidebarProvider, StableNavigateProvider, useStatusbarItems }
}

type HostModules = Awaited<ReturnType<typeof importHost>>

function renderDoors({ $layoutTree, PortalSidebar, group, RootTooltipProvider, SidebarProvider, StableNavigateProvider, useStatusbarItems }: HostModules) {
  // The sessions pane is on screen: both doors live with it.
  $layoutTree.set(group(['sessions'], { active: 'sessions', id: 'sessions-group' }))

  const sidebar = render(
    <MemoryRouter>
      <StableNavigateProvider><RootTooltipProvider><SidebarProvider>
        <PortalSidebar
          currentView="chat"
          onArchiveSession={noop}
          onBranchSession={noop}
          onDeleteSession={noop}
          onLoadMoreSessions={noop}
          onManageCronJob={noop}
          onNavigate={noop}
          onNewSessionInWorkspace={noop}
          onNewSessionSplit={noop}
          onResumeSession={noop}
          onRetrySessions={noopAsync}
          onTriggerCronJob={noopAsync}
        />
      </SidebarProvider></RootTooltipProvider></StableNavigateProvider>
    </MemoryRouter>
  )

  const statusbar = renderHook(
    () =>
      useStatusbarItems({
        agentsOpen: false,
        changeSessionCwd: noopAsync,
        chatOpen: true,
        commandCenterOpen: false,
        extraLeftItems: [],
        extraRightItems: [],
        freshDraftReady: false,
        gatewayState: 'ready',
        inferenceStatus: null,
        openAgents: noop,
        openCommandCenterSection: noop,
        requestGateway: async () => undefined as never,
        statusSnapshot: null,
        toggleCommandCenter: noop
      }),
    { wrapper: MemoryRouter }
  )

  const doors = () => ({
    dropdown: sidebar.container.querySelector('[data-slot="profile-dropdown"]') !== null,
    agentPicker: sidebar.container.querySelectorAll('[data-slot="new-session-split"] [role="combobox"]').length,
    picker: statusbar.result.current.leftStatusbarItems.some(item => item.id === 'profile-switcher' && !item.hidden),
    rail: sidebar.container.querySelector('[data-slot="profile-rail"]') !== null
  })

  return doors
}

describe.each([
  { host: 'Webapp', webapp: true },
  { host: 'native Desktop', webapp: false }
])('$host', ({ webapp }) => {
  let host: HostModules

  beforeAll(async () => {
    host = await importHost(webapp)
  })

  afterAll(() => {
    delete (window as SurfaceWindow).__JAEGER_UI_SURFACE__
    vi.resetModules()
  })

  it('keeps one agent picker when the historical rail preference changes', () => {
    const doors = renderDoors(host)
    const expected = { agentPicker: 1, dropdown: false, picker: false, rail: false }
    const before = host.prefs.$profileRailVisible.get()
    expect(doors()).toEqual(expected)
    act(() => host.prefs.toggleProfileRailVisible())
    expect(host.prefs.$profileRailVisible.get()).toBe(!before)
    expect(doors()).toEqual(expected)
  })
})
