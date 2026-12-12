// @vitest-environment jsdom
import { expect, it, vi } from 'vitest'

import { listenForMenuActions } from './mac-menu'

it('reveals a pasted local Activity link without replacing a restored tab at startup', () => {
  const focusExisting = vi.fn()
  let local = true
  const path = location.href
  history.replaceState(null, '', '#/sess_bot_coder?profile=default')
  const stop = listenForMenuActions({local: () => local, open: vi.fn(), newChat: () => null, focusExisting})
  try {
    expect(focusExisting).not.toHaveBeenCalled()
    window.dispatchEvent(new Event('hashchange'))
    local = false
    window.dispatchEvent(new Event('hashchange'))
    local = true
    history.replaceState(null, '', '#/sess_other?profile=remote')
    window.dispatchEvent(new Event('hashchange'))
    expect(focusExisting.mock.calls).toEqual([['sess_bot_coder']])
  } finally {
    stop()
    history.replaceState(null, '', path)
  }
})

it('uses the existing new chat and session actions only in the connected workbench', () => {
  const open = vi.fn()
  const start = vi.fn()
  let ready = false
  const send = (detail: unknown) => !window.dispatchEvent(new CustomEvent('jaeger:menu', { cancelable: true, detail }))
  const stop = listenForMenuActions({ local: () => ready, open, newChat: () => start })
  try {
    expect(send({ action: 'new' })).toBe(false)
    expect(send({ action: 'open', sessionId: 's1' })).toBe(false)
    ready = true
    expect(send({ action: 'new' })).toBe(true)
    expect(send({ action: 'open', sessionId: 's1' })).toBe(true)
    expect(send({ action: 'open', sessionId: '' })).toBe(false)
    expect(send({ action: 'approve', sessionId: 's1' })).toBe(false)
    expect(start).toHaveBeenCalledTimes(1)
    expect(open.mock.calls).toEqual([['s1']])
  } finally {
    stop()
  }
  expect(send({ action: 'new' })).toBe(false)
})
