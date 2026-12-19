import test from 'node:test';
import assert from 'node:assert/strict';
import http from 'node:http';
import { RestClient } from '../gateway/rest.ts';
import {
  ACTIVE_MACHINE_STORAGE_KEY,
  LOCAL_MACHINE_ID,
  formatMachineMeta,
  loadSelectedMachineId,
  mergeRemoteMachines,
  resolveSelectedMachineId,
  saveSelectedMachineId,
  summarizeMachines,
} from './remote-machines.ts';

test('mergeRemoteMachines merges local host, H23 peers, and remote hosts with dedupe and status sorting', () => {
  const list = mergeRemoteMachines({
    localLabel: 'Mac Studio',
    localOnline: true,
    localHost: '127.0.0.1',
    peers: [
      {
        peer_id: 'p-mini',
        name: 'Mac mini',
        base_url: 'http://192.168.1.44:33418',
        remote_bot_id: 'jaeger',
        local_bot_id: 'jaeger',
        scope: 'message',
        has_outbound_token: false,
        has_inbound_token: false,
        enabled: true,
        status: 'online',
        last_seen_at: 1734620000,
        last_error: null,
        last_latency_ms: 11.6,
        notes: 'LAN gateway',
        created_at: 1734620000,
        updated_at: 1734620000,
      },
      {
        peer_id: 'p-lab',
        name: 'Lab Node',
        base_url: 'http://192.168.1.88:33418',
        remote_bot_id: 'jaeger',
        local_bot_id: 'jaeger',
        scope: 'message',
        has_outbound_token: false,
        has_inbound_token: false,
        enabled: true,
        status: 'offline',
        last_seen_at: null,
        last_error: 'timeout',
        last_latency_ms: null,
        notes: 'Garage bench',
        created_at: 1734620000,
        updated_at: 1734620000,
      },
    ],
    remoteHosts: [
      // Duplicate of Mac mini by IP should be skipped
      { alias: 'mac-mini-ssh', hostname: '192.168.1.44', user: 'matthew', port: 22, enabled: true, notes: '', online: true },
      { alias: 'NAS Box', hostname: '192.168.1.50', user: 'admin', port: 22, enabled: true, notes: 'UNAS Pro', online: true, latencyMs: 4 },
      { alias: 'Disabled Host', hostname: '192.168.1.99', user: 'dev', port: 22, enabled: false, notes: '' },
    ],
  });

  assert.deepEqual(
    list.map((m) => [m.id, m.label, m.status]),
    [
      [LOCAL_MACHINE_ID, 'Mac Studio', 'online'],
      ['peer:p-mini', 'Mac mini', 'online'],
      ['remote:NAS Box', 'NAS Box', 'online'],
      ['remote:Disabled Host', 'Disabled Host', 'offline'],
      ['peer:p-lab', 'Lab Node', 'offline'],
    ],
  );
  assert.deepEqual(summarizeMachines(list), { total: 5, online: 3 });
  assert.equal(formatMachineMeta(list[0]), 'This host');
  assert.equal(formatMachineMeta(list[1]), '12 ms');
  assert.equal(formatMachineMeta(list[3]), 'Disabled');
  assert.equal(formatMachineMeta(list[4]), 'Offline');
});

test('selected machine persistence resolves valid ids and falls back to local host', () => {
  const store = new Map<string, string>();
  const fakeStorage = {
    getItem: (k: string) => store.get(k) ?? null,
    setItem: (k: string, v: string) => { store.set(k, v); },
  };
  saveSelectedMachineId('peer:p-mini', fakeStorage);
  assert.equal(store.get(ACTIVE_MACHINE_STORAGE_KEY), 'peer:p-mini');
  assert.equal(loadSelectedMachineId(fakeStorage), 'peer:p-mini');

  const machines = mergeRemoteMachines({ localLabel: 'Mac Studio', localOnline: true });
  assert.equal(resolveSelectedMachineId(machines, 'peer:missing'), LOCAL_MACHINE_ID);
});

test('RestClient parses H23 /v1/peers, /v1/peers/{id}/ping, and /v1/remote/hosts', async () => {
  const server = http.createServer((req, res) => {
    res.setHeader('Content-Type', 'application/json');
    if (req.method === 'GET' && req.url === '/v1/peers') {
      res.end(JSON.stringify({
        ok: true,
        peers: [{
          peer_id: 'mini-1',
          name: 'Mac mini',
          base_url: 'http://192.168.1.44:33418',
          remote_bot_id: 'jaeger',
          local_bot_id: 'jaeger',
          scope: 'message',
          enabled: true,
          status: 'online',
          last_seen_at: 1734620000,
          last_error: null,
          last_latency_ms: 9,
          notes: 'Office Mac mini',
        }],
        summary: { total: 1, enabled: 1, online: 1 },
      }));
      return;
    }
    if (req.method === 'POST' && req.url === '/v1/peers/mini-1/ping') {
      res.end(JSON.stringify({
        ok: true, reachable: true, http_status: 200, latency_ms: 7, error: null,
        peer: { peer_id: 'mini-1', name: 'Mac mini', base_url: 'http://192.168.1.44:33418', enabled: true, status: 'online', last_latency_ms: 7 },
      }));
      return;
    }
    if (req.method === 'GET' && req.url === '/v1/remote/hosts') {
      res.end(JSON.stringify({
        ok: true,
        hosts: [{ alias: 'build-box', hostname: '192.168.1.70', user: 'matthew', port: 22, enabled: true, notes: 'Build runner', status: 'online' }],
      }));
      return;
    }
    res.statusCode = 404;
    res.end(JSON.stringify({ ok: false, error: 'not found' }));
  });

  await new Promise<void>((resolve) => server.listen(0, '127.0.0.1', resolve));
  const addr = server.address();
  const port = typeof addr === 'object' && addr ? addr.port : 0;
  try {
    const client = new RestClient({ baseUrl: 'http://127.0.0.1:' + port });
    const peerRes = await client.listPeers();
    assert.equal(peerRes.peers.length, 1);
    assert.equal(peerRes.peers[0].name, 'Mac mini');
    assert.equal(peerRes.summary.online, 1);

    const ping = await client.pingPeer('mini-1');
    assert.equal(ping.ok, true);
    assert.equal(ping.latency_ms, 7);
    assert.equal(ping.peer.peer_id, 'mini-1');

    const hosts = await client.listRemoteHosts();
    assert.equal(hosts.length, 1);
    assert.equal(hosts[0].alias, 'build-box');
    assert.equal(hosts[0].status, 'online');
  } finally {
    server.close();
  }
});
