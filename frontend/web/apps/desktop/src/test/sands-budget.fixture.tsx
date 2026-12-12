// Loaded only by dev/scripts/check_sands_budget.py in its own browser process.
import { createRoot } from 'react-dom/client'

import { Sands } from '../app/awake/sands'
import { gatewayApi } from '../lib/workbench-backend'
import { WorkbenchChat } from '../lib/workbench-chat'

const mount = document.body.appendChild(document.createElement('div'))
const root = createRoot(mount)
let frames = 0
const clear = CanvasRenderingContext2D.prototype.clearRect
CanvasRenderingContext2D.prototype.clearRect = function (...args) {
  if (mount.contains(this.canvas)) frames++
  return clear.apply(this, args)
}

type Sample = 'off' | 'visible' | 'busy' | 'low-power' | 'hidden' | 'reduced-motion' | 'static'
  | 'mac-low-power' | 'mac-occluded'
const outcomes = new Map<string, string>()
const chat = new WorkbenchChat(WebSocket, gatewayApi(window.fetch.bind(window)), frame => {
  const event = frame.params as { type: string; payload: { text: string; turn_id: string; status: string } }
  if (event?.type === 'message.complete' && event.payload.status === 'complete') {
    outcomes.set(event.payload.turn_id, event.payload.text)
  }
}, () => {})

Object.assign(window, {
  framesDrawn: () => frames,
  showScene: (mode: Sample) => {
    mount.style.transform = mode === 'hidden' ? 'translateY(200vh)' : 'none'
    document.documentElement.dataset.jaegerSceneBudget =
      mode === 'mac-low-power' ? 'low-power' : mode === 'mac-occluded' ? 'hidden' : 'active'
    window.dispatchEvent(new Event('jaeger:scene-budget'))
    root.render(mode === 'off' ? null :
      <Sands busy={mode === 'busy'} lifetime={3600} motion={mode !== 'static'} lowPower={mode === 'low-power'} />)
  },
  sceneTurn: async (cwd: string) => {
    const sid = (await chat.rpc('session.create', { cwd }) as { session_id: string }).session_id
    const text = crypto.randomUUID()
    const start = performance.now()
    const result = await chat.rpc('prompt.submit', { session_id: sid, text }) as { request_id: string }
    while (!outcomes.has(result.request_id) && performance.now() - start < 5000) {
      await new Promise(resolve => setTimeout(resolve, 2))
    }
    if (outcomes.get(result.request_id) !== text) throw new Error('Lost the expected chat completion')
    return performance.now() - start
  }
})
