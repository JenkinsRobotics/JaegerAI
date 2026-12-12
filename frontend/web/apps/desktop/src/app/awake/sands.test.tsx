import { cleanup, render } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'

import { Sands } from './sands'

afterEach(() => {
  cleanup()
  vi.useRealTimers()
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
  delete document.documentElement.dataset.jaegerSceneBudget
})

it('stops on hide, respects live power and motion changes, and ignores late observer events', () => {
  vi.useFakeTimers()
  const hidden = vi.spyOn(document, 'hidden', 'get').mockReturnValue(false)
  const reduce = Object.assign(new EventTarget(), { matches: false })
  vi.stubGlobal('matchMedia', () => reduce)
  let intersect: (visible: boolean) => void
  const disconnect = vi.fn()
  vi.stubGlobal('IntersectionObserver', class {
    constructor(notify: (entries: Array<{ isIntersecting: boolean }>) => void) {
      intersect = visible => notify([{ isIntersecting: visible }])
    }
    observe() {}
    disconnect = disconnect
  })
  const noop = () => {}
  const clear = vi.fn()
  const context = {
    clearRect: clear, drawImage: noop, setTransform: noop, beginPath: noop, moveTo: noop,
    lineTo: noop, stroke: noop, ellipse: noop, closePath: noop, fill: noop, fillRect: noop,
    createRadialGradient: () => ({ addColorStop: noop })
  } as unknown as CanvasRenderingContext2D
  vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue(context)
  const { unmount } = render(<Sands lifetime={3600} busy={false} motion />)
  function frames() {
    clear.mockClear()
    vi.advanceTimersByTime(1000)
    return clear.mock.calls.length
  }
  function signal(value: string) {
    document.documentElement.dataset.jaegerSceneBudget = value
    window.dispatchEvent(new Event('jaeger:scene-budget'))
  }
  expect(frames()).toBe(0)
  intersect!(true)
  expect(frames()).toBe(8)
  signal('low-power')
  expect(frames()).toBe(4)
  hidden.mockReturnValue(true)
  document.dispatchEvent(new Event('visibilitychange'))
  expect(frames()).toBe(0)
  hidden.mockReturnValue(false)
  document.dispatchEvent(new Event('visibilitychange'))
  expect(frames()).toBe(4)
  signal('hidden')
  expect(frames()).toBe(0)
  signal('active')
  expect(frames()).toBe(8)
  reduce.matches = true
  reduce.dispatchEvent(new Event('change'))
  expect(frames()).toBe(0)
  reduce.matches = false
  reduce.dispatchEvent(new Event('change'))
  expect(frames()).toBe(8)
  intersect!(false)
  expect(frames()).toBe(0)
  unmount()
  expect(disconnect).toHaveBeenCalledOnce()
  intersect!(true)
  signal('active')
  expect(clear).not.toHaveBeenCalled()
  expect(vi.getTimerCount()).toBe(0)
})
