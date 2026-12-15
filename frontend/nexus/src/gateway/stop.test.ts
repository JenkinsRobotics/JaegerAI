import assert from 'node:assert/strict';
import { test } from 'node:test';
import { createGateway } from './index.ts';
import { RpcSocket } from './ws.ts';

function gate() {
  let resolve!: () => void;
  const promise = new Promise<void>((done) => { resolve = done; });
  return { promise, resolve };
}

for (const delay of ['connect', 'reply']) {
  test(`Stop delayed at ${delay} never targets B, but a fresh Stop can`, async (t) => {
    const gateway = createGateway({ url: 'http://fixture.invalid' });
    const stops: unknown[] = [];
    let active = 0;
    const received = gate();
    const release = gate();
    let pauseConnect = false;
    t.mock.method(RpcSocket.prototype, 'connect', async () => {
      if (!pauseConnect) return;
      pauseConnect = false;
      received.resolve();
      await release.promise;
    });
    t.mock.method(RpcSocket.prototype, 'request', async (method: string, params: Record<string, unknown>) => {
      if (method === 'prompt.submit') {
        return { admitted: true, session_id: 's', request_id: params.prompt, execution_generation: ++active };
      }
      assert.equal(method, 'prompt.stop');
      const generation = params.execution_generation;
      stops.push(generation);
      received.resolve();
      await release.promise;
      return { ok: generation === active, session_id: 's', execution_generation: active,
        detail: generation === active ? 'Stopped' : `stale_generation: expected ${active}, got ${generation}` };
    });

    await gateway.send('s', 'A');
    pauseConnect = delay === 'connect';
    const pending = gateway.stop('s');
    await received.promise;
    await gateway.send('s', 'B');
    release.resolve();
    const result = await pending.catch((error: Error) => error);
    assert.deepEqual(stops, [1]);
    assert.match(String(result), /stale_generation/);
    await gateway.stop('s');
    assert.deepEqual(stops, [1, 2]);
  });
}
