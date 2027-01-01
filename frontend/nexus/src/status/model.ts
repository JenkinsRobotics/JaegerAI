// Status bar: turns gateway facts into the bar's connection state and one line of text.
// Pure functions only (tested with node); the hook in useStatusBar.ts feeds them from the one client.
import type { EstopStatus, RoutingInfo, SystemSnapshot } from '../gateway/index.ts';

export type StatusBarConnection = 'connected' | 'offline' | 'local';

export type StatusBarFacts = {
  healthy: boolean; // the gateway answered its health check with ok
  version: string; // gateway version from /health
  uiVersion: string;
  primaryModel: string; // configured primary model id, '' when unset
  routingMode: string; // 'jev' (the gateway picks per task) or 'primary_fallback' (one fixed model)
  effort: 'low' | 'medium' | 'high' | null; // thinking effort from the routing settings
  approvalsMode: string; // the gateway's approvals posture, as it names it
  monitor: SystemSnapshot | null;
  estop?: EstopStatus | null;
};

import manifest from '../../package.json' with {type: 'json'};
export const UI_VERSION = manifest.version;

const pct = (v: number | null | undefined): string | null => (v === null || v === undefined ? null : `${Math.round(v)}%`);
const gb = (v: number | null | undefined): string | null => (v === null || v === undefined || v < 1 ? null : `${v.toFixed(1)}G`);

/** The routing chip: "Smart" when the gateway chooses a model per task, otherwise the fixed model. */
export function routingChip(facts: Pick<StatusBarFacts, 'routingMode' | 'primaryModel'>): string {
  if (facts.routingMode === 'jev') return 'Smart';
  return facts.primaryModel || 'No model';
}

/** The one line shown in the bar: machine load first (when reported), then the routing, model and versions. */
export function statusBarText(facts: StatusBarFacts): string {
  const parts: string[] = [];
  if (facts.estop?.active) parts.push(facts.estop.reason ? `E-STOP (${facts.estop.reason})` : 'E-STOP');
  const m = facts.monitor;
  const cpu = pct(m?.cpuPct), gpu = pct(m?.gpuPct), ram = pct(m?.ramPct), swap = gb(m?.swapGb);
  if (cpu) parts.push(`CPU ${cpu}`);
  if (gpu !== null) parts.push(`GPU ${gpu}`);
  if (ram) parts.push(`RAM ${ram}`);
  if (swap) parts.push(`Swap ${swap}`);
  if (m?.pressure && m.pressure !== 'nominal') parts.push(m.pressure);
  parts.push(routingChip(facts));
  if (facts.routingMode === 'jev' && facts.primaryModel) parts.push(facts.primaryModel);
  parts.push(`UI v${facts.uiVersion}`);
  parts.push(`backend v${facts.version || 'unknown'}`);
  return parts.join('  ·  ');
}

export function statusBarConnection(facts: Pick<StatusBarFacts, 'healthy'>): StatusBarConnection {
  return facts.healthy ? 'connected' : 'offline';
}

export function emptyStatusBarFacts(): StatusBarFacts {
  return { healthy: false, version: '', uiVersion: UI_VERSION, primaryModel: '', routingMode: 'primary_fallback', effort: null, approvalsMode: 'unknown', monitor: null, estop: null };
}

export function effortLabel(effort: 'low' | 'medium' | 'high' | null): string {
  return effort === 'low' ? 'Low' : effort === 'high' ? 'High' : 'Med';
}

/** Machine-load chips: only the values the gateway reported, in a fixed order. */
export function loadChips(monitor: SystemSnapshot | null | undefined): [label: string, value: string][] {
  if (!monitor) return [];
  const out: [string, string][] = [];
  if (monitor.cpuPct !== null) out.push(['CPU', `${Math.round(monitor.cpuPct)}%`]);
  if (monitor.gpuPct !== null) out.push(['GPU', `${Math.round(monitor.gpuPct)}%`]);
  if (monitor.ramPct !== null) out.push(['RAM', `${Math.round(monitor.ramPct)}%`]);
  if (monitor.swapGb !== null && monitor.swapGb >= 1) out.push(['Swap', `${monitor.swapGb.toFixed(1)}G`]);
  if (monitor.pressure && monitor.pressure !== 'nominal') out.push(['Pressure', monitor.pressure]);
  return out;
}

/** How the approvals posture reads in the bar: a friendly name for the modes Jaeger defines, the raw name otherwise. */
export function approvalsLabel(source: string | { approvalMode?: string; autonomyMode?: string } | null): string {
  // Autonomy is not confirmation of the profile's approval policy.
  const mode = typeof source === 'string' ? source : source?.approvalMode ?? '';
  const known: Record<string, string> = {
    manual: 'Manual', ask: 'Manual', strict: 'Manual', safe: 'Manual', plan: 'Manual',
    smart: 'Smart', auto: 'Smart', off: 'Off', yolo: 'Off', unattended: 'Off', balanced: 'Auto edits',
    ask_on_write: 'unknown',
    auto_accept_edits: 'Auto edits',
    read_only: 'Read only',
    full_access: 'Full access',
  };
  return known[mode] ?? (mode || 'unknown');
}

export type Effort = 'low' | 'medium' | 'high';

/** The bar's chip labels, in Hermes's wording: the user chip shows the name as it is given. */
export function userChipLabel(user: string | null | undefined): string {
  const name = (user ?? '').trim();
  return name || 'Local user';
}

/** "client v<UI version>" and "backend v<version>", as Hermes's two version pills read. */
export function versionChipLabel(kind: 'client' | 'backend', version: string | null | undefined): string {
  const v = (version ?? '').trim();
  return v ? `${kind} v${v}` : `${kind} vunknown`;
}

/* The collapse control's remembered choice (Hermes remembers whether its bar is open). */
export const STATUS_COLLAPSED_KEY = 'nexus.status.collapsed';

/** Only the exact saved "true" collapses the bar: anything else (missing, corrupt, old) shows it. */
export function parseStatusCollapsed(raw: string | null | undefined): boolean {
  return raw === 'true';
}

export function statusCollapsedValue(collapsed: boolean): string {
  return collapsed ? 'true' : 'false';
}

/** Reads the remembered choice; a store that cannot be read leaves the bar open. */
export function loadStatusCollapsed(storage: Pick<Storage, 'getItem'> | null | undefined): boolean {
  try {
    return parseStatusCollapsed(storage?.getItem(STATUS_COLLAPSED_KEY) ?? null);
  } catch {
    return false;
  }
}

/** Remembers the choice; a store that cannot be written is ignored (the bar still toggles for this visit). */
export function saveStatusCollapsed(storage: Pick<Storage, 'setItem'> | null | undefined, collapsed: boolean): void {
  try {
    storage?.setItem(STATUS_COLLAPSED_KEY, statusCollapsedValue(collapsed));
  } catch {
    /* private mode or a full quota: nothing to remember */
  }
}
export function workspaceLabel(path:string):string {
  const value=path.trim();
  if(!value)return 'Workspace';
  return value.split(/[\\/]/).filter(Boolean).at(-1) || '/';
}

/** Status bar chip text for the global emergency stop control. */
export function estopChipLabel(estop: EstopStatus | null | undefined): string {
  return estop?.active ? 'E-Stop ON' : 'E-Stop';
}
