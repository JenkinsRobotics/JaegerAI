import test from 'node:test';
import assert from 'node:assert/strict';

test('the worker renders a flowchart with a read-only self accessor, then reuses the worker', async () => {
  const outputs: {src?: string}[] = [];
  const timer = globalThis.setTimeout;
  const keys = ['self', 'onmessage', 'postMessage', 'document'] as const;
  const previous = keys.map(key => Object.getOwnPropertyDescriptor(globalThis, key));
  const get = () => globalThis;
  try {
    Object.defineProperties(globalThis, {
      self: {get, configurable: true},
      postMessage: {value: (value: {src: string}) => outputs.push(value), configurable: true},
    });
    await import('./diagram.worker.ts');
    for (const source of ['flowchart TD\nA --> B', 'sequenceDiagram\nA->>B: Hi']) {
      await self.onmessage!(new MessageEvent('message', {data: {source, dark: true}}));
      assert.match(outputs.at(-1)?.src ?? '', /^data:image\/svg\+xml/);
      assert.equal(Object.getOwnPropertyDescriptor(globalThis, 'self')?.get, get);
      assert.equal(globalThis.setTimeout, timer);
      assert.equal(typeof document, 'undefined');
    }
  } finally {
    keys.forEach((key, index) => {
      const descriptor = previous[index];
      if (descriptor) Object.defineProperty(globalThis, key, descriptor);
      else Reflect.deleteProperty(globalThis, key);
    });
    globalThis.setTimeout = timer;
  }
});
