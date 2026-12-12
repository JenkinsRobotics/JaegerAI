// @vitest-environment jsdom
import { afterEach, expect, it, vi } from 'vitest'

afterEach(() => {
  localStorage.clear()
  window.history.replaceState(null, '', '/')
  delete document.documentElement.dataset.portalDensity
  delete document.documentElement.dataset.portalReadingWidth
})

it('applies the current reading preferences when an older URL requests the retired layout', async () => {
  localStorage.setItem('hermes.desktop.agentShell.v1', 'false')
  localStorage.setItem('hermes.desktop.portalDensity.v1', 'compact')
  localStorage.setItem('hermes.desktop.portalReadingWidth.v1', 'wide')
  window.history.replaceState(null, '', '/?shell=classic')
  vi.resetModules()
  const { installPortalBootAttributes } = await import('./portal-boot')

  installPortalBootAttributes()

  expect(document.documentElement.dataset.portalDensity).toBe('compact')
  expect(document.documentElement.dataset.portalReadingWidth).toBe('wide')
})
