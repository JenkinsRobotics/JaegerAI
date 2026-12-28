import { describe, it } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { JAEGER_GATEWAY_WS_PATH } from '../jaeger-gateway-contract.generated.ts';
import { toWebSocketUrl } from './ws.ts';

const GENERATED_PATH = fileURLToPath(new URL('../jaeger-gateway-contract.generated.ts', import.meta.url));
const GATEWAY_INDEX_PATH = fileURLToPath(new URL('./index.ts', import.meta.url));
const GATEWAY_WS_PATH = fileURLToPath(new URL('./ws.ts', import.meta.url));

/** Events handled in gateway/index.ts that arrive via SSE rather than GATEWAY_EVENTS. */
const KNOWN_DUAL_TRANSPORT_EVENTS = new Set(['coordination.stream', 'session.cleared']);

/** Events in GatewayEventMap not yet wired into gateway/index.ts translateEvent(). */
const KNOWN_UNHANDLED_EVENTS = new Set(['session.updated', 'tool.progress']);

function extractInterfaceKeys(source: string, interfaceName: string): Set<string> {
  const startRe = new RegExp(`export interface ${interfaceName}\\s*\\{`);
  const m = startRe.exec(source);
  assert.ok(m, `Could not find interface ${interfaceName} in generated contract`);
  const bodyStart = m.index + m[0].length;
  let depth = 1;
  let i = bodyStart;
  while (i < source.length && depth > 0) {
    if (source[i] === '{') depth++;
    else if (source[i] === '}') depth--;
    i++;
  }
  const body = source.slice(bodyStart, i - 1);
  const keys = new Set<string>();
  for (const line of body.split('\n')) {
    const km = /^\s*"([a-z][a-z0-9_]*\.[a-zA-Z0-9_]+)"\s*:/.exec(line);
    if (km) keys.add(km[1]);
  }
  return keys;
}

describe('Nexus <-> Jaeger Gateway generated wire contract', () => {
  it('uses the canonical WebSocket path from jaeger-gateway-contract.generated.ts', () => {
    assert.equal(toWebSocketUrl('http://127.0.0.1:33418'), `ws://127.0.0.1:33418${JAEGER_GATEWAY_WS_PATH}`);
    assert.equal(toWebSocketUrl('https://gateway.local/'), `wss://gateway.local${JAEGER_GATEWAY_WS_PATH}`);
  });

  it('calls only canonical JSON-RPC methods declared in RpcMethods', () => {
    const generated = readFileSync(GENERATED_PATH, 'utf8');
    const canonicalMethods = extractInterfaceKeys(generated, 'RpcMethods');
    assert.ok(canonicalMethods.size >= 10, `Expected >= 10 canonical RPC methods, got ${canonicalMethods.size}`);

    const called = new Set<string>();
    const callRe = /\.(?:call|request)\(\s*['"]([a-z][a-z0-9_]*\.[a-zA-Z0-9_]+)['"]/g;
    for (const file of [GATEWAY_INDEX_PATH, GATEWAY_WS_PATH]) {
      const text = readFileSync(file, 'utf8');
      for (const m of text.matchAll(callRe)) {
        called.add(m[1]);
      }
    }
    assert.ok(called.size >= 5, `Expected >= 5 RPC method calls, got ${called.size}`);
    const unknown = [...called].filter((name) => !canonicalMethods.has(name)).sort();
    assert.deepEqual(unknown, [], `Unknown JSON-RPC method(s) called by Nexus: ${unknown.join(', ')}`);
  });

  it('maintains bidirectional parity between gateway/index.ts handlers and GatewayEventMap', () => {
    const generated = readFileSync(GENERATED_PATH, 'utf8');
    const canonicalEvents = extractInterfaceKeys(generated, 'GatewayEventMap');
    assert.ok(canonicalEvents.size >= 15, `Expected >= 15 canonical events, got ${canonicalEvents.size}`);

    const indexSrc = readFileSync(GATEWAY_INDEX_PATH, 'utf8');
    const handled = new Set<string>();
    for (const m of indexSrc.matchAll(/case\s+['"]([a-z][a-z0-9_]*\.[a-zA-Z0-9_]+)['"]\s*:/g)) {
      handled.add(m[1]);
    }
    for (const m of indexSrc.matchAll(/event\.event\s*===\s*['"]([a-z][a-z0-9_]*\.[a-zA-Z0-9_]+)['"]/g)) {
      handled.add(m[1]);
    }

    const unknownHandled = [...handled]
      .filter((ev) => !canonicalEvents.has(ev) && !KNOWN_DUAL_TRANSPORT_EVENTS.has(ev))
      .sort();
    assert.deepEqual(unknownHandled, [], `Unknown WS event(s) handled in gateway/index.ts: ${unknownHandled.join(', ')}`);

    const unhandled = [...canonicalEvents]
      .filter((ev) => !handled.has(ev) && !KNOWN_UNHANDLED_EVENTS.has(ev))
      .sort();
    assert.deepEqual(unhandled, [], `Canonical GatewayEventMap event(s) unhandled in gateway/index.ts: ${unhandled.join(', ')}`);

    // Ensure allowlists stay fresh
    const staleUnhandled = [...KNOWN_UNHANDLED_EVENTS].filter((ev) => handled.has(ev));
    assert.deepEqual(staleUnhandled, [], `Remove now-handled event(s) from KNOWN_UNHANDLED_EVENTS: ${staleUnhandled.join(', ')}`);
    const staleDual = [...KNOWN_DUAL_TRANSPORT_EVENTS].filter((ev) => canonicalEvents.has(ev) || !handled.has(ev));
    assert.deepEqual(staleDual, [], `Update stale KNOWN_DUAL_TRANSPORT_EVENTS: ${staleDual.join(', ')}`);
  });
});
