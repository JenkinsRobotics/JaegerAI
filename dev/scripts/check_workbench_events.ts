/** In-browser proof for the production workbench adapter and canonical Gateway socket.
 * Built into a temporary file by check_workbench_events.py. No test server routes.
 */
import { installWorkbenchGateway } from '../../frontend/web/apps/desktop/src/lib/workbench-gateway'
import { JAEGER_GATEWAY_WS_PATH } from '../../frontend/web/apps/desktop/src/lib/jaeger-gateway-contract.generated'

type Frame = { id?: string; method?: string; params?: any; result?: any; error?: { message: string } }

function check(value: unknown, reason: string): asserts value {
  if (!value) throw new Error(reason)
}

async function until<T>(find: () => T | undefined, label: string): Promise<T> {
  const deadline = performance.now() + 8_000
  while (performance.now() < deadline) {
    const value = find()
    if (value !== undefined) return value
    await new Promise(resolve => setTimeout(resolve, 15))
  }
  throw new Error('Timed out waiting for ' + label)
}

async function exercise(project: string) {
  const wire: any[] = []
  const delivered: Frame[] = []
  const canonical: WebSocket[] = []
  // Observe actual browser frames before the production adapter translates them.
  window.WebSocket = class extends WebSocket {
    constructor(url: string | URL, protocols?: string | string[]) {
      super(url, protocols)
      const target = new URL(url)
      check(target.host === location.host && target.pathname === JAEGER_GATEWAY_WS_PATH, 'Unexpected socket target')
      canonical.push(this)
      this.addEventListener('message', event => {
        const frame = JSON.parse(String(event.data))
        if (frame.method === 'event') wire.push(frame.params)
      })
    }
  }
  installWorkbenchGateway()
  async function connect() {
    const socket = new WebSocket('ws://' + location.host + '/api/ws')
    socket.addEventListener('message', event => delivered.push(JSON.parse(String(event.data))))
    await until(() => socket.readyState === WebSocket.OPEN ? true : undefined, 'workbench handshake')
    return socket
  }

  let ui = await connect()
  async function rpc(method: string, params = {}) {
    const id = crypto.randomUUID()
    ui.send(JSON.stringify({ id, method, params, jsonrpc: '2.0' }))
    const frame = await until(() => delivered.find(row => row.id === id), method)
    if (frame.error) throw new Error(method + ': ' + frame.error.message)
    return frame.result
  }
  const events = (type: string, sid: string) => delivered.filter(row =>
    row.method === 'event' && row.params.type === type && row.params.session_id === sid)
  const create = async (name: string): Promise<string> =>
    (await rpc('session.create', { title: name, cwd: project })).session_id
  const submit = async (sid: string, prompt: string) =>
    rpc('prompt.submit', { session_id: sid, submission_id: 'run-' + prompt, text: prompt })
  async function completion(sid: string, text: string, status: string) {
    const done = await until(() => events('message.complete', sid)[0], 'turn completion')
    const payload = done.params.payload
    check(payload.text === text && payload.status === status, 'Incorrect final content or status for ' + text)
    check(payload.persisted_turn.complete === (status === 'complete'), 'False persistence verdict')
    check(done.params.execution_generation > 0 && done.params.authority_epoch > 0, 'Missing generation fence')
    return done.params
  }

  const runtime = await rpc('client.hello')
  check(runtime.session_authority && Number(runtime.replay_epoch) > 0, 'Unavailable session authority')
  const hold = await create('interrupt')
  const held = await submit(hold, 'interrupt')
  await until(() => events('message.delta', hold)[0], 'held turn')
  const receipt = await until(() => events('scheduled.result', hold)[0], 'routine result in an active chat')
  const rowId = receipt.params.payload.message_id
  check(Number.isSafeInteger(rowId) && receipt.params.payload.content.includes('fixture-routine-receipt'),
    'Routine did not deliver its committed receipt')
  const streams = await Promise.all(Array.from({ length: 4 }, async (_, index) => {
    const prompt = 'parallel-' + index
    const sid = await create(prompt)
    const admission = await submit(sid, prompt)
    const result = await completion(sid, prompt + '/first/done', 'complete')
    check(result.admission_id === admission.admission_id, 'Completion crossed session boundaries')
    const deltas = events('message.delta', sid).map(row => row.params.payload)
    check(deltas.length === 2 && deltas[0].text === prompt + '/first' && deltas[0].offset === 0 &&
      deltas[1].text === '/done' && deltas[1].offset === deltas[0].text.length, 'Lost, repeated or reordered deltas')
    check(events('message.start', sid).length === 1, 'Multiple stream starts')
    check(events('reasoning.delta', sid)[0]?.params.payload.text === 'fixture-progress', 'Missing secondary stream')
    const start = events('tool.start', sid)[0]?.params.payload
    const finish = events('tool.complete', sid)[0]?.params.payload
    check(start?.tool === 'fixture' && finish?.call_id === start.call_id && finish.output === prompt, 'Misrouted tool receipt')
    check(events('status.update', sid).some(row =>
      row.params.payload.kind === 'recovery_wait' && row.params.payload.text === 'Retrying fixture'), 'Recovery notice dropped')
    check(events('session.info', sid).some(row => row.params.payload.running), 'Turn never entered running state')
    return sid
  }))
  check(new Set(streams).size === 4, 'Concurrent conversations collapsed')
  check(!events('message.complete', hold).length, 'Unrelated stream interrupted a pending turn')
  const stopped = await rpc('prompt.stop', { session_id: hold, execution_generation: held.execution_generation })
  check(stopped.interrupted, 'The current turn was not interrupted')
  const interruption = await completion(hold, 'Aborted: Stopped by owner', 'interrupted')
  check(interruption.admission_id === held.admission_id, 'Stop crossed request boundaries')
  const terminal = wire.filter(row => row.event === 'message.complete' && row.session_id === hold)
  check(terminal.length === 1 && terminal[0].payload.verdict === 'interrupted' &&
    terminal[0].payload.request_id === interruption.admission_id &&
    terminal[0].payload.content === interruption.payload.text, 'Incorrect canonical Stop event')

  const first = streams[0]
  await rpc('session.mutate', { session_id: first, payload: { title: 'Renamed', pinned: true } })
  await until(() => wire.find(row => row.event === 'session.updated' && row.session_id === first), 'canonical session update')
  check(events('session.updated', first).some(row => row.params.payload.title === 'Renamed'), 'Missing session change')
  const approvals: Record<string, string> = {}
  for (const verdict of ['approved', 'denied']) {
    const sid = await create(verdict)
    await submit(sid, verdict)
    const getRequests = () => delivered.filter(row => row.method === 'approval' && row.params.session_id === sid)
    let request = await until(() => getRequests()[0], 'approval request')
    if (verdict === 'approved') {
      const previous = ui
      canonical[0].close(4000, 'fixture interruption')
      await until(() => previous.readyState === WebSocket.CLOSED ? true : undefined, 'transport disconnect')
      ui = await connect()
      await rpc('session.resume', { session_id: sid })
      const replay = await until(() => getRequests()[1], 'replayed approval')
      check(replay.id === request.id, 'A reconnect replaced the outstanding approval')
      request = replay
    }
    const requestId = request.params.request_id
    approvals[requestId] = verdict
    ui.send(JSON.stringify({ id: request.id, jsonrpc: '2.0', result: { choice: verdict === 'approved' ? 'once' : 'deny' } }))
    await completion(sid, verdict, 'complete')
    await until(() => wire.find(row => row.event === 'request.cancel' && row.payload.prompt_id === requestId), 'approval close')
    check(getRequests().length === (verdict === 'approved' ? 2 : 1), 'Duplicate approval displayed')
  }

  const resumed = await rpc('session.resume', { session_id: hold })
  check(resumed.messages.filter((row: any) => row.row_id === rowId && row.text.includes('fixture-routine-receipt')).length === 1 &&
    events('scheduled.result', hold).length === 1, 'Lost or repeated routine result on reconnect')
  const replay = await rpc('session.resume', { session_id: first })
  check(replay.title === 'Renamed' && replay.pinned, 'Lost metadata on reconnect')
  check(replay.messages.filter((row: any) => row.role === 'assistant' && row.text === 'parallel-0/first/done').length === 1,
    'History lost or duplicated the answer')
  check((await submit(first, 'parallel-0')).replayed, 'A retried input was admitted twice')
  check(canonical.length === 2 && events('message.complete', first).length === 1, 'Reconnect duplicated live delivery')
  return { wire, approvals, streams, hold }
}

Object.assign(window, { exerciseWorkbench: exercise })
