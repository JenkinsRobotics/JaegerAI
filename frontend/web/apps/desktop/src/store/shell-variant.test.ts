// @vitest-environment jsdom
import { afterEach, expect, it } from 'vitest'

// Import the shipped module explicitly, outside Vitest’s policy fixture.
import { $portalPreferred, installShellAttribute } from './shell-variant.ts'

afterEach(() => {
  localStorage.clear()
  window.history.replaceState(null, '', '/')
})

it('serves the Jaeger layout when an older client requests the retired layout', () => {
  localStorage.setItem('hermes.desktop.agentShell.v1', 'false')
  window.history.replaceState(null, '', '/?shell=classic')
  const root = document.createElement('div')

  const cleanup = installShellAttribute(root)
  expect(root.dataset.shell).toBe('portal')
  expect($portalPreferred.get()).toBe(true)
  cleanup()
  expect(root.dataset.shell).toBeUndefined()
})
