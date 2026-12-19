// Pure model for the Hermes-style Remote Machines sidebar/drawer section.
// Merges the local host, H23 LAN peer gateways (/v1/peers), and authorized remote hosts (/v1/remote/hosts).
import type { PeerLinkRecord, RemoteHostRecord } from '../gateway/types.ts';

export type MachineStatus = 'online' | 'offline' | 'checking';
export type MachineSource = 'local' | 'peer' | 'remote';

export type RemoteMachine = {
  id: string;
  label: string;
  role: string;
  status: MachineStatus;
  source: MachineSource;
  host?: string;
  peerId?: string;
  latencyMs?: number | null;
  lastSeenAt?: number | null;
  lastError?: string | null;
  enabled: boolean;
};

export type MachineStorage = Pick<Storage, 'getItem' | 'setItem'>;

export const ACTIVE_MACHINE_STORAGE_KEY = 'jaeger.nexus.activeMachine';
export const LOCAL_MACHINE_ID = 'local:this-host';

function normalizeHostKey(raw?: string): string {
  if (!raw) return '';
  return raw
    .trim()
    .toLowerCase()
    .replace(/^https?:\/\//, '')
    .replace(/\/.*$/, '')
    .replace(/:\d+$/, '');
}

function peerStatus(peer: PeerLinkRecord): MachineStatus {
  if (!peer.enabled) return 'offline';
  const s = peer.status.trim().toLowerCase();
  if (s === 'online' || s === 'connected' || s === 'healthy' || s === 'ok') return 'online';
  if (s === 'checking' || s === 'connecting' || s === 'pinging') return 'checking';
  return 'offline';
}

function remoteHostStatus(host: RemoteHostRecord): MachineStatus {
  if (!host.enabled) return 'offline';
  if (host.online === true) return 'online';
  if (host.online === false) return 'offline';
  const s = (host.status ?? '').trim().toLowerCase();
  if (s === 'online' || s === 'connected' || s === 'healthy' || s === 'ok') return 'online';
  if (s === 'checking' || s === 'connecting') return 'checking';
  return 'offline';
}

export function mergeRemoteMachines(input: {
  localLabel?: string;
  localOnline: boolean;
  localHost?: string;
  peers?: PeerLinkRecord[];
  remoteHosts?: RemoteHostRecord[];
}): RemoteMachine[] {
  const localLabel = (input.localLabel ?? '').trim() || 'Mac Studio';
  const localEntry: RemoteMachine = {
    id: LOCAL_MACHINE_ID,
    label: localLabel,
    role: 'This host',
    status: input.localOnline ? 'online' : 'offline',
    source: 'local',
    host: input.localHost || '127.0.0.1',
    enabled: true,
  };

  const seenKeys = new Set<string>([
    localLabel.toLowerCase(),
    normalizeHostKey(input.localHost),
  ]);
  const out: RemoteMachine[] = [localEntry];

  for (const peer of input.peers ?? []) {
    const labelKey = peer.name.trim().toLowerCase();
    const hostKey = normalizeHostKey(peer.base_url);
    if (hostKey && seenKeys.has(hostKey)) continue;
    if (labelKey && seenKeys.has(labelKey)) continue;
    if (labelKey) seenKeys.add(labelKey);
    if (hostKey) seenKeys.add(hostKey);
    out.push({
      id: 'peer:' + peer.peer_id,
      label: peer.name.trim() || peer.peer_id,
      role: peer.notes.trim() || 'LAN peer',
      status: peerStatus(peer),
      source: 'peer',
      host: peer.base_url || undefined,
      peerId: peer.peer_id,
      latencyMs: peer.last_latency_ms,
      lastSeenAt: peer.last_seen_at,
      lastError: peer.last_error,
      enabled: peer.enabled,
    });
  }

  for (const host of input.remoteHosts ?? []) {
    const label = host.alias.trim() || host.hostname.trim();
    const labelKey = label.toLowerCase();
    const hostKey = normalizeHostKey(host.hostname);
    if ((hostKey && seenKeys.has(hostKey)) || (labelKey && seenKeys.has(labelKey))) continue;
    if (labelKey) seenKeys.add(labelKey);
    if (hostKey) seenKeys.add(hostKey);
    out.push({
      id: 'remote:' + host.alias,
      label,
      role: host.notes.trim() || (host.user ? host.user + '@' + host.hostname : 'Remote host'),
      status: remoteHostStatus(host),
      source: 'remote',
      host: host.hostname || undefined,
      latencyMs: host.latencyMs ?? null,
      lastSeenAt: host.lastSeenAt ?? null,
      enabled: host.enabled,
    });
  }

  const rank = (m: RemoteMachine): number => {
    if (m.source === 'local') return 0;
    if (m.status === 'online') return 1;
    if (m.status === 'checking') return 2;
    return 3;
  };
  return out.sort((a, b) => rank(a) - rank(b) || a.label.localeCompare(b.label));
}

export function summarizeMachines(machines: readonly RemoteMachine[]): { total: number; online: number } {
  let online = 0;
  for (const m of machines) {
    if (m.status === 'online') online += 1;
  }
  return { total: machines.length, online };
}

export function formatMachineMeta(machine: RemoteMachine): string {
  if (machine.source === 'local') {
    return machine.status === 'online' ? 'This host' : 'Gateway offline';
  }
  if (machine.status === 'checking') return 'Checking…';
  if (machine.status === 'online') {
    if (typeof machine.latencyMs === 'number' && Number.isFinite(machine.latencyMs)) {
      return Math.max(1, Math.round(machine.latencyMs)) + ' ms';
    }
    return machine.role;
  }
  return machine.enabled ? 'Offline' : 'Disabled';
}

export function resolveSelectedMachineId(
  machines: readonly RemoteMachine[],
  storedId: string | null | undefined,
): string {
  if (storedId && machines.some((m) => m.id === storedId)) return storedId;
  return machines[0]?.id ?? LOCAL_MACHINE_ID;
}

export function loadSelectedMachineId(storage?: MachineStorage | null): string | null {
  try {
    const s = storage ?? (typeof localStorage !== 'undefined' ? localStorage : null);
    return s?.getItem(ACTIVE_MACHINE_STORAGE_KEY) || null;
  } catch {
    return null;
  }
}

export function saveSelectedMachineId(id: string, storage?: MachineStorage | null): void {
  try {
    const s = storage ?? (typeof localStorage !== 'undefined' ? localStorage : null);
    s?.setItem(ACTIVE_MACHINE_STORAGE_KEY, id);
  } catch {
    // Device preference only.
  }
}
