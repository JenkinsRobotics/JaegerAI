import assert from 'node:assert/strict'

import { test } from 'vitest'

import { CLASSIC_TITLEBAR_HEIGHT, PORTAL_TITLEBAR_HEIGHT, windowButtonPosition } from './window-chrome'
import { createWindowChromeBands } from './window-chrome-bands'

function fakeWindow() {
  const closed: (() => void)[] = []

  return {
    positions: [] as { x: number; y: number }[],
    close: () => closed.forEach(listener => listener()),
    isDestroyed: () => false,
    once: (_event: 'closed', listener: () => void) => closed.push(listener),
    setWindowButtonPosition(position: { x: number; y: number }) {
      this.positions.push(position)
    }
  }
}

test('saved preferences leave each window in its own titlebar band', () => {
  const relaid: unknown[] = []
  const bands = createWindowChromeBands({ isMac: true, portal: true, relayout: win => relaid.push(win) })
  const chat = fakeWindow()
  const browser = fakeWindow()

  bands.track(chat, 'chat')
  bands.track(browser, 'browser')
  assert.deepEqual(chat.positions, [windowButtonPosition(PORTAL_TITLEBAR_HEIGHT)])
  assert.deepEqual(browser.positions, [windowButtonPosition(CLASSIC_TITLEBAR_HEIGHT)])
  assert.equal(bands.titlebarHeightFor(bands.kindOf(chat)), PORTAL_TITLEBAR_HEIGHT)

  bands.applyPreferences({ 'hermes.desktop.agentShell.v1': 'false' })
  assert.equal(bands.titlebarHeightFor(bands.kindOf(chat)), PORTAL_TITLEBAR_HEIGHT)
  assert.equal(bands.titlebarHeightFor(bands.kindOf(browser)), CLASSIC_TITLEBAR_HEIGHT)
  assert.deepEqual(relaid, [])

})

test('only macOS seats traffic lights', () => {
  const bands = createWindowChromeBands({ isMac: false, portal: true, relayout: () => undefined })
  const win = fakeWindow()

  bands.track(win, 'chat')
  assert.deepEqual(win.positions, [])
})
