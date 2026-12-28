// Typed Gateway adapter for live Agent Machine Status shown in the Chat tab.
// Aggregates real backend endpoints (health, systemMonitor, listPeers, listRemoteHosts)
// without exposing URLs or raw payloads to UI components.
import type { Gateway } from './types.ts';
import { mergeRemoteMachines, summarizeMachines } from '../app-shell/remote-machines.ts';

export type AgentMachineStatusTone = 'online' | 'degraded' | 'offline' | 'checking';

export type AgentMachineStatusSnapshot = {
  hostLabel: string;
  tone: AgentMachineStatusTone;
  statusText: string;
  loadSummary?: string;
  onlineCount: number;
  totalCount: number;
};

export function formatMachineStatusBadge(snap: AgentMachineStatusSnapshot): {
  label: string;
  meta: string;
  title: string;
} {
  const parts: string[] = [snap.statusText];
  if (snap.loadSummary) parts.push(snap.loadSummary);
  if (snap.totalCount > 1) parts.push(`${snap.onlineCount}/${snap.totalCount} hosts`);
  const meta = parts.join(' · ');
  const title = `${snap.hostLabel} — ${meta}. Click to open System & Machine status.`;
  return { label: snap.hostLabel, meta, title };
}

export async function resolveAgentMachineStatus(
  gateway: Pick<Gateway, 'health'> & Partial<Pick<Gateway, 'systemMonitor' | 'listPeers' | 'listRemoteHosts'>>,
): Promise<AgentMachineStatusSnapshot> {
  const [healthRes, monRes, peersRes, hostsRes] = await Promise.allSettled([
    gateway.health(),
    gateway.systemMonitor ? gateway.systemMonitor() : Promise.resolve(null),
    gateway.listPeers ? gateway.listPeers() : Promise.resolve([]),
    gateway.listRemoteHosts ? gateway.listRemoteHosts() : Promise.resolve([]),
  ]);

  const health = healthRes.status === 'fulfilled' ? healthRes.value : null;
  const monitor = monRes.status === 'fulfilled' ? monRes.value : null;
  const peers = peersRes.status === 'fulfilled' && Array.isArray(peersRes.value) ? peersRes.value : [];
  const remoteHosts = hostsRes.status === 'fulfilled' && Array.isArray(hostsRes.value) ? hostsRes.value : [];

  const localOnline = Boolean(health?.ok);
  const hostLabel =
    (typeof health?.machineName === 'string' && health.machineName.trim()) ||
    'Mac Studio';

  const machines = mergeRemoteMachines({
    localLabel: hostLabel,
    localOnline,
    peers,
    remoteHosts,
  });
  const { total, online } = summarizeMachines(machines);

  const pressure = String(monitor?.pressure || '').trim().toLowerCase();
  const elevatedPressure = pressure === 'high' || pressure === 'critical' || pressure === 'serious';
  const memPct =
    typeof monitor?.ramPct === 'number' && Number.isFinite(monitor.ramPct)
      ? Math.round(monitor.ramPct)
      : null;

  let tone: AgentMachineStatusTone = localOnline ? 'online' : 'offline';
  let statusText = localOnline ? 'Online' : 'Offline';
  if (localOnline && elevatedPressure) {
    tone = 'degraded';
    statusText = 'High load';
  }

  let loadSummary: string | undefined;
  if (localOnline && memPct !== null) {
    loadSummary = `${memPct}% RAM`;
  } else if (localOnline && elevatedPressure) {
    loadSummary = `${pressure} pressure`;
  }

  return {
    hostLabel,
    tone,
    statusText,
    ...(loadSummary ? { loadSummary } : {}),
    onlineCount: online,
    totalCount: total,
  };
}
