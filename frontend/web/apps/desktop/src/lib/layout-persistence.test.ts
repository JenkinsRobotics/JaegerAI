// @vitest-environment jsdom
import { afterEach, beforeEach, expect, it, vi } from 'vitest'

import type { InterfaceMode } from '@/store/interface-mode'

import { createLayoutPersistence, LAYOUT_KEYS, type LayoutScope } from './layout-persistence'
import { Codecs } from './persisted'

const portal = (mode: InterfaceMode): LayoutScope => ({ mode })

beforeEach(() => window.localStorage.clear())
afterEach(() => vi.unstubAllGlobals())

const stored = () =>
  Object.fromEntries(
    Array.from({ length: window.localStorage.length }, (_, i) => {
      const key = window.localStorage.key(i)!

      return [key, window.localStorage.getItem(key)]
    })
  )

it('isolates invalid records and keeps auxiliary layouts off primary storage', () => {
  window.localStorage.setItem(LAYOUT_KEYS.preset, 'user-custom')
  window.localStorage.setItem(`${LAYOUT_KEYS.panes}.portal.simple`, 'invalid-json')
  const primary = createLayoutPersistence(portal('advanced'), true)
  const $panes = primary.atom(LAYOUT_KEYS.panes, () => ({ width: 200 }))
  $panes.set({ width: 300 })
  primary.change(portal('simple'), () => {})
  expect($panes.get()).toEqual({ width: 200 })
  primary.change(portal('advanced'), () => {})
  expect($panes.get()).toEqual({ width: 300 })

  const before = stored()
  const aux = createLayoutPersistence(portal('simple'), false)
  const $preset = aux.atom(LAYOUT_KEYS.preset, () => 'default', Codecs.text)
  expect($preset.get()).toBe('default')
  $preset.set('auxiliary')
  aux.change(portal('advanced'), () => {})
  $preset.set('auxiliary-advanced')
  aux.change(portal('simple'), () => {})
  expect($preset.get()).toBe('auxiliary')
  expect(stored()).toEqual(before)
})

it('scopes the redesign per interface mode without touching the classic Simple layout', () => {
  window.localStorage.setItem(`${LAYOUT_KEYS.preset}.simple`, 'sidebar-left')
  const scope = createLayoutPersistence(portal('simple'), true)
  const $preset = scope.atom(LAYOUT_KEYS.preset, () => 'fallback', Codecs.text)
  expect($preset.get()).toBe('fallback')
  $preset.set('portal-simple-pick')
  scope.change(portal('advanced'))
  expect($preset.get()).toBe('fallback')
  scope.change(portal('simple'))
  expect($preset.get()).toBe('portal-simple-pick')
  expect(window.localStorage.getItem(`${LAYOUT_KEYS.preset}.simple`)).toBe('sidebar-left')
})

it('never writes another window’s layout when a scope switch arrives from that window', () => {
  // Two main windows share storage; the flag flips in A and reaches B by storage event.
  const a = createLayoutPersistence(portal('simple'), true)
  const b = createLayoutPersistence(portal('simple'), true)
  const $treeA = a.atom(LAYOUT_KEYS.tree, () => 'default', Codecs.json<string>(), true)
  const $treeB = b.atom(LAYOUT_KEYS.tree, () => 'default', Codecs.json<string>(), true)
  a.change(portal('advanced'))
  b.change(portal('advanced'))
  $treeA.set('tool-panel')
  a.write(LAYOUT_KEYS.tree, JSON.stringify('tool-panel'))
  a.change(portal('simple'))
  b.change(portal('simple'))
  expect(window.localStorage.getItem(`${LAYOUT_KEYS.tree}.portal`)).toBe('"tool-panel"')
  expect($treeB.get()).toBe('default')

  // A change this window made in memory only (a resize mid-gesture) is still saved on the way out.
  b.change(portal('advanced'))
  $treeB.set('mid-resize')
  b.change(portal('simple'))
  expect(window.localStorage.getItem(`${LAYOUT_KEYS.tree}.portal`)).toBe('"mid-resize"')
})
