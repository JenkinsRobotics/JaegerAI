import test from 'node:test';
import assert from 'node:assert/strict';
import { formatMachineStatusBadge, resolveAgentMachineStatus } from '../gateway/machine-status.ts';

test('resolveAgentMachineStatus merges local health, RAM load, and online peer hosts', async () => {
  const snap = await resolveAgentMachineStatus({
    health: async () => ({ ok: true, version: '0.0.9', model: 'auto', machineName: 'Mac Studio' }),
    systemMonitor: async () => ({ ramPct: 41.7, cpuPct: 18, gpuPct: 5, swapGb: 0, cores: 16, pressure: 'normal' }),
    listPeers: async () => [
      {
        peer_id: 'p1',
        name: 'MacBook Pro',
        base_url: 'http://100.64.0.2:33418',
        status: 'online',
        enabled: true,
        notes: 'LAN peer',
        last_latency_ms: 12,
        last_seen_at: 1000,
        last_error: null,
      },
    ] as never,
    listRemoteHosts: async () => [],
  });
  assert.equal(snap.hostLabel, 'Mac Studio');
  assert.equal(snap.tone, 'online');
  assert.equal(snap.statusText, 'Online');
  assert.equal(snap.loadSummary, '42% RAM');
  assert.equal(snap.onlineCount, 2);
  assert.equal(snap.totalCount, 2);

  const badge = formatMachineStatusBadge(snap);
  assert.equal(badge.label, 'Mac Studio');
  assert.equal(badge.meta, 'Online · 42% RAM · 2/2 hosts');
});

test('resolveAgentMachineStatus reports degraded under high memory pressure and offline when health fails', async () => {
  const degraded = await resolveAgentMachineStatus({
    health: async () => ({ ok: true, version: '0.0.9', model: 'auto', machineName: 'Mac Studio' }),
    systemMonitor: async () => ({ ramPct: 91, cpuPct: 75, gpuPct: 40, swapGb: 2, cores: 16, pressure: 'high' }),
  });
  assert.equal(degraded.tone, 'degraded');
  assert.equal(degraded.statusText, 'High load');
  assert.equal(degraded.loadSummary, '91% RAM');

  const offline = await resolveAgentMachineStatus({
    health: async () => { throw new Error('unreachable'); },
  });
  assert.equal(offline.tone, 'offline');
  assert.equal(offline.statusText, 'Offline');
  assert.equal(offline.onlineCount, 0);
});
