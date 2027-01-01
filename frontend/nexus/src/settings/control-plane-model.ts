import { modelTitle, selectable } from '../gateway/modelCatalog.ts';
// Control Plane: pure model/formatting/state helpers (no DOM, no network) so they can be tested with node --test.
import type { GatewayRunRecord, ModelInfo, RoutingInfo, SubagentRun } from '../gateway/types.ts';

type Rec = Record<string, unknown>;
const isRec = (v: unknown): v is Rec => typeof v === 'object' && v !== null && !Array.isArray(v);
const str = (v: unknown): string => (typeof v === 'string' ? v : typeof v === 'number' && Number.isFinite(v) ? String(v) : '');
const number = (v: unknown): number | null => (typeof v === 'number' && Number.isFinite(v) ? v : null);

// ---------- Capability tiers & routing ----------

export type RoutingMode = 'primary_fallback' | 'jev';
export const ROUTING_MODES: { id: RoutingMode; label: string }[] = [
  { id: 'primary_fallback', label: 'Primary + fallback' },
  { id: 'jev', label: 'JEV hybrid (local/cloud decider)' },
];

export function routingMode(routing: RoutingInfo | undefined): RoutingMode {
  return routing?.routing_mode === 'jev' ? 'jev' : 'primary_fallback';
}

export type CapabilityTierId = 'local-routine' | 'standard' | 'deep-coding' | 'private-only';

/**
 * The four capability tiers. The gateway's routing config (GET /v1/models/routing,
 * jaeger_models/hybrid_routing.py) has no capability_tiers field today, so each tier maps onto the
 * routing slot that serves the same workload. If a later gateway adds capability_tiers/tiers,
 * that value is shown instead (see readTiers).
 */
export const CAPABILITY_TIERS: { id: CapabilityTierId; label: string; slot: string; hint: string }[] = [
  { id: 'local-routine', label: 'Local routine', slot: 'background', hint: 'Fast tier for background work, subagents and routines' },
  { id: 'standard', label: 'Standard', slot: 'primary', hint: 'Main chat, coding and reasoning model' },
  { id: 'deep-coding', label: 'Deep coding', slot: 'coding_model', hint: 'Model used for coding work' },
  { id: 'private-only', label: 'Private only', slot: 'jev_local_model', hint: 'Local model kept on this computer for private work' },
];

export type TierRow = {
  id: string;
  label: string;
  hint: string;
  model: string;
  fallback: string;
  /** Routing slot this row writes to, or null when the row came from a gateway tiers object. */
  slot: string | null;
  source: 'gateway-tiers' | 'slot';
};

function tierModel(value: unknown): { model: string; fallback: string } {
  if (typeof value === 'string') return { model: value, fallback: '' };
  if (isRec(value)) return { model: str(value.model) || str(value.primary), fallback: str(value.fallback) };
  return { model: '', fallback: '' };
}

export function readTiers(routing: RoutingInfo | undefined): TierRow[] {
  const r: Rec = routing ?? {};
  const tiers = isRec(r.capability_tiers) ? r.capability_tiers : isRec(r.tiers) ? r.tiers : null;
  if (tiers) {
    const known = CAPABILITY_TIERS.map(t => t.id) as string[];
    const ids = [...known.filter(id => id in tiers), ...Object.keys(tiers).filter(id => !known.includes(id))];
    return ids.map(id => {
      const def = CAPABILITY_TIERS.find(t => t.id === id);
      const { model, fallback } = tierModel(tiers[id]);
      return { id, label: def?.label ?? id, hint: def?.hint ?? '', model, fallback, slot: null, source: 'gateway-tiers' as const };
    });
  }
  return CAPABILITY_TIERS.map(t => ({
    id: t.id,
    label: t.label,
    hint: t.hint,
    model: t.slot === 'primary' ? str(r.primary) : str(r[t.slot]),
    fallback: t.id === 'standard' ? str(r.fallback) : '',
    slot: t.slot,
    source: 'slot' as const,
  }));
}

/** PUT /v1/models/routing patch that saves one tier's model (and fallback, for the standard tier). */
export function tierPatch(row: TierRow, model: string, fallback?: string): Rec {
  if (row.slot) {
    const patch: Rec = { [row.slot]: model.trim() };
    if (row.id === 'standard' && fallback !== undefined) patch.fallback = fallback.trim();
    return patch;
  }
  const value = fallback !== undefined ? { model: model.trim(), fallback: fallback.trim() } : model.trim();
  return { capability_tiers: { [row.id]: value } };
}

/** Model ids offered in a tier picker: the catalog plus whatever is currently configured. */
export function modelChoices(models: ModelInfo[], current: string[]): { id: string; label: string }[] {
  const out = models.filter(selectable).map(m => ({ id: m.id, label: modelTitle(m) }));
  for (const id of current) if (id && !out.some(o => o.id === id)) out.push({ id, label: id });
  return out;
}

// ---------- Provider health & cooldowns ----------

export type ProviderInfo = { id: string; name: string; kind: string; configured: boolean; connected: boolean; detail: string };
export type ProviderRest = { providerKey: string; reason: string; streak: number; until: number; updatedAt: number | null };
export type ProviderStat = { provider: string; calls: number; errors: number; avgLatencyMs: number | null; costUsd: number };

export function readProviders(body: unknown): ProviderInfo[] {
  const rows = isRec(body) && Array.isArray(body.providers) ? body.providers : [];
  return rows.filter(isRec).map(p => ({
    id: str(p.id),
    name: str(p.name) || str(p.id),
    kind: str(p.kind),
    configured: p.configured === true,
    connected: p.connected === true,
    detail: str(p.detail),
  })).filter(p => p.id);
}

export function readRests(body: unknown): ProviderRest[] {
  const rows = isRec(body) && Array.isArray(body.rests) ? body.rests : [];
  return rows.filter(isRec).map(r => ({
    providerKey: str(r.provider_key).toLowerCase(),
    reason: str(r.reason),
    streak: number(r.streak) ?? 0,
    until: number(r.until) ?? 0,
    updatedAt: number(r.updated_at),
  })).filter(r => r.providerKey);
}

/** Per-provider totals from GET /v1/models/telemetry ledger.models[]. Errors = rate-limit hits. */
export function readTelemetryStats(body: unknown): { stats: ProviderStat[]; totalCostUsd: number | null; windowDays: number | null } {
  const ledger = isRec(body) && isRec(body.ledger) ? body.ledger : {};
  const rows = Array.isArray(ledger.models) ? ledger.models.filter(isRec) : [];
  const byProvider = new Map<string, { calls: number; errors: number; latencySum: number; latencyCalls: number; costUsd: number }>();
  for (const m of rows) {
    const provider = (str(m.provider) || 'unknown').toLowerCase();
    const acc = byProvider.get(provider) ?? { calls: 0, errors: 0, latencySum: 0, latencyCalls: 0, costUsd: 0 };
    const calls = number(m.calls) ?? 0;
    acc.calls += calls;
    acc.errors += number(m.rate_limit_hits) ?? 0;
    const lat = number(m.avg_latency_ms);
    if (lat !== null && calls > 0) { acc.latencySum += lat * calls; acc.latencyCalls += calls; }
    acc.costUsd += number(m.total_cost_usd) ?? 0;
    byProvider.set(provider, acc);
  }
  const stats = [...byProvider].map(([provider, a]) => ({
    provider, calls: a.calls, errors: a.errors,
    avgLatencyMs: a.latencyCalls ? Math.round(a.latencySum / a.latencyCalls) : null,
    costUsd: a.costUsd,
  }));
  return { stats, totalCostUsd: number(ledger.total_estimated_cost_usd), windowDays: number(ledger.window_days) };
}

export type ProviderHealth = 'healthy' | 'resting' | 'disconnected';
export type ProviderRow = {
  id: string; name: string; health: ProviderHealth; statusLabel: string;
  restReason: string; restUntil: number | null; errors: number | null; avgLatencyMs: number | null; detail: string;
};

function matchesProvider(key: string, id: string): boolean {
  const k = key.toLowerCase(), p = id.toLowerCase();
  return k === p || k.startsWith(p + ':') || k.startsWith(p + '/') || k.startsWith(p + '@');
}

export function countdown(seconds: number): string {
  const s = Math.max(0, Math.ceil(seconds));
  if (s >= 3600) return Math.floor(s / 3600) + 'h ' + String(Math.floor((s % 3600) / 60)).padStart(2, '0') + 'm';
  if (s >= 60) return Math.floor(s / 60) + 'm ' + String(s % 60).padStart(2, '0') + 's';
  return s + 's';
}

export function providerRows(providers: ProviderInfo[], rests: ProviderRest[], stats: ProviderStat[], nowMs: number): ProviderRow[] {
  const now = nowMs / 1000;
  const ids = providers.map(p => p.id);
  // Providers that only appear in rests/telemetry still get a row.
  const extra = [...rests.map(r => r.providerKey), ...stats.map(s => s.provider)]
    .filter(k => !ids.some(id => matchesProvider(k, id)))
    .filter((k, i, all) => all.indexOf(k) === i);
  const list: ProviderInfo[] = [...providers, ...extra.map(k => ({ id: k, name: k, kind: '', configured: true, connected: true, detail: '' }))];
  return list.map(p => {
    const rest = rests.filter(r => matchesProvider(r.providerKey, p.id) && r.until > now).sort((a, b) => b.until - a.until)[0];
    const mine = stats.filter(s => matchesProvider(s.provider, p.id));
    const calls = mine.reduce((n, s) => n + s.calls, 0);
    const lat = mine.filter(s => s.avgLatencyMs !== null);
    const health: ProviderHealth = rest ? 'resting' : p.connected ? 'healthy' : 'disconnected';
    const statusLabel = health === 'resting'
      ? 'Resting · ' + countdown(rest!.until - now)
      : health === 'healthy' ? 'Healthy' : p.configured ? 'Disconnected' : 'Not configured';
    return {
      id: p.id, name: p.name, health, statusLabel,
      restReason: rest ? rest.reason.replaceAll('_', ' ') : '',
      restUntil: rest ? rest.until : null,
      errors: mine.length ? mine.reduce((n, s) => n + s.errors, 0) : null,
      avgLatencyMs: lat.length ? Math.round(lat.reduce((n, s) => n + (s.avgLatencyMs ?? 0) * Math.max(1, s.calls), 0) / lat.reduce((n, s) => n + Math.max(1, s.calls), 0)) : null,
      detail: p.detail + (calls ? (p.detail ? ' · ' : '') + calls + ' calls' : ''),
    };
  });
}

// ---------- Budgets & spend ----------

export type Efficiency = {
  cloudSpend24hUsd: number | null;
  dailyBudgetUsd: number | null;
  autonomousBudgetUsd: number | null;
  ownerPreview: Rec | null;
  autonomousPreview: Rec | null;
};

export function readEfficiency(body: unknown): Efficiency | null {
  if (!isRec(body)) return null;
  return {
    cloudSpend24hUsd: number(body.cloud_spend_24h_usd),
    dailyBudgetUsd: number(body.daily_cloud_budget_usd),
    autonomousBudgetUsd: number(body.autonomous_cloud_budget_usd),
    ownerPreview: isRec(body.owner_route_preview) ? body.owner_route_preview : null,
    autonomousPreview: isRec(body.autonomous_route_preview) ? body.autonomous_route_preview : null,
  };
}

export type BusinessBudgets = { dailyCapUsd: number | null; dailySpentUsd: number | null; dailyRemainingUsd: number | null; lifetimeSpentUsd: number | null };

export function readBusinessBudgets(body: unknown): BusinessBudgets | null {
  const b = isRec(body) && isRec(body.budgets) ? body.budgets : null;
  if (!b || !Object.keys(b).length) return null;
  return {
    dailyCapUsd: number(b.daily_cap_usd),
    dailySpentUsd: number(b.daily_spent_usd),
    dailyRemainingUsd: number(b.daily_remaining_usd),
    lifetimeSpentUsd: number(b.lifetime_spent_usd),
  };
}

export type Enforcement = { active: boolean; label: string; reasons: string[] };

/** Hard-block / force-local: spend at or over a cap, or the governor preview already forcing local. */
export function enforcement(routing: RoutingInfo | undefined, eff: Efficiency | null): Enforcement {
  const reasons: string[] = [];
  const spend = eff?.cloudSpend24hUsd ?? null;
  const daily = number(routing?.daily_cloud_budget_usd) ?? eff?.dailyBudgetUsd ?? null;
  const auto = number(routing?.autonomous_cloud_budget_usd) ?? eff?.autonomousBudgetUsd ?? null;
  if (spend !== null && daily !== null && daily > 0 && spend >= daily) reasons.push('24h cloud spend ' + usd(spend) + ' is at or over the daily cap ' + usd(daily));
  if (spend !== null && auto !== null && auto > 0 && spend >= auto) reasons.push('24h cloud spend ' + usd(spend) + ' is at or over the autonomous cap ' + usd(auto));
  for (const [who, p] of [['Owner chat', eff?.ownerPreview], ['Autonomous work', eff?.autonomousPreview]] as const) {
    if (p && p.override === true && p.target === 'local') reasons.push(who + ' is being forced local (' + (str(p.reason) || 'governor override').replaceAll('_', ' ') + ')');
  }
  const active = reasons.length > 0;
  return { active, label: active ? 'Hard-block / force-local active' : 'Cloud allowed (no cap reached)', reasons };
}

export function usd(value: number | null | undefined): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return '—';
  return '$' + (Math.abs(value) < 0.01 && value !== 0 ? value.toFixed(4) : value.toFixed(2));
}

/** Parse a budget input. Empty, negative or non-numeric input is rejected (null). */
export function parseBudget(input: string): number | null {
  const t = input.trim().replace(/^\$/, '');
  if (!t) return null;
  const n = Number(t);
  return Number.isFinite(n) && n >= 0 ? Math.round(n * 100) / 100 : null;
}

export type Allowance = { provider: string; remainingPercent: number; resetsAt: string };

/** Provider remaining allowance % from the model catalog's usage.remaining_percent. */
export function providerAllowances(models: ModelInfo[]): Allowance[] {
  const out = new Map<string, Allowance>();
  for (const m of models) {
    const pct = m.usage?.remaining_percent;
    if (typeof pct !== 'number' || !Number.isFinite(pct)) continue;
    const provider = m.provider || 'unknown';
    const prev = out.get(provider);
    if (!prev || pct < prev.remainingPercent) out.set(provider, { provider, remainingPercent: pct, resetsAt: m.usage?.resets_at ?? '' });
  }
  return [...out.values()];
}

// ---------- Active background jobs ----------

export type JobRow = {
  key: string; kind: 'run' | 'subagent'; id: string; title: string; status: string; startedAt: number | null; canControl: boolean;
};

const ACTIVE_RUN = new Set(['queued', 'running', 'in_progress', 'active', 'pending']);

export function isActiveRun(status: string): boolean { return ACTIVE_RUN.has(status.toLowerCase()); }

export function jobRows(runs: GatewayRunRecord[], subagents: SubagentRun[]): JobRow[] {
  const rows: JobRow[] = [];
  for (const r of runs) if (isActiveRun(r.status)) rows.push({
    key: 'run:' + r.run_id, kind: 'run', id: r.run_id,
    title: r.prompt.trim().slice(0, 120) || 'Run ' + r.run_id,
    status: r.status, startedAt: r.started_at ?? r.created_at, canControl: true,
  });
  for (const s of subagents) if (s.status === 'running') rows.push({
    key: 'subagent:' + s.agentId, kind: 'subagent', id: s.agentId,
    title: s.title || s.role || s.agentId, status: s.status,
    startedAt: s.startedAt, canControl: s.canStop !== false,
  });
  return rows.sort((a, b) => (b.startedAt ?? 0) - (a.startedAt ?? 0));
}

export function ago(startedAt: number | null, nowMs: number): string {
  if (startedAt === null || !Number.isFinite(startedAt) || startedAt <= 0) return '';
  const ms = startedAt > 1e12 ? startedAt : startedAt * 1000;
  const s = Math.max(0, Math.round((nowMs - ms) / 1000));
  if (s < 60) return s + 's';
  if (s < 3600) return Math.floor(s / 60) + 'm';
  return Math.floor(s / 3600) + 'h ' + Math.floor((s % 3600) / 60) + 'm';
}

export function errorText(e: unknown, fallback: string): string {
  return e instanceof Error && e.message ? e.message : fallback;
}
