import { test } from 'node:test';
import assert from 'node:assert/strict';
import {
  ago, countdown, enforcement, isActiveRun, jobRows, modelChoices, parseBudget, providerAllowances, providerRows,
  readBusinessBudgets, readEfficiency, readProviders, readRests, readTelemetryStats, readTiers, routingMode, tierPatch, usd,
} from './control-plane-model.ts';
import type { GatewayRunRecord, ModelInfo, RoutingInfo, SubagentRun } from '../gateway/types.ts';

const routing = (extra: Record<string, unknown> = {}): RoutingInfo => ({ primary: 'cloud:big', fallback: 'local:small', primaryPinned: false, ...extra });

test('routing mode defaults to primary_fallback and recognises jev', () => {
  assert.equal(routingMode(undefined), 'primary_fallback');
  assert.equal(routingMode(routing()), 'primary_fallback');
  assert.equal(routingMode(routing({ routing_mode: 'jev' })), 'jev');
  assert.equal(routingMode(routing({ routing_mode: 'weird' })), 'primary_fallback');
});

test('capability tiers map onto routing slots when the gateway has no tiers object', () => {
  const rows = readTiers(routing({ background: 'local:fast', coding_model: 'cloud:coder', jev_local_model: 'local:private' }));
  assert.deepEqual(rows.map(r => r.id), ['local-routine', 'standard', 'deep-coding', 'private-only']);
  assert.deepEqual(rows.map(r => r.model), ['local:fast', 'cloud:big', 'cloud:coder', 'local:private']);
  assert.equal(rows[1].fallback, 'local:small');
  assert.ok(rows.every(r => r.source === 'slot'));
  assert.deepEqual(tierPatch(rows[0], ' local:new '), { background: 'local:new' });
  assert.deepEqual(tierPatch(rows[1], 'cloud:x', 'local:y'), { primary: 'cloud:x', fallback: 'local:y' });
  assert.deepEqual(tierPatch(rows[3], ''), { jev_local_model: '' });
});

test('capability tiers read a gateway capability_tiers/tiers object when present', () => {
  const rows = readTiers(routing({ capability_tiers: { standard: { model: 'a', fallback: 'b' }, 'private-only': 'c', extra: 'd' } }));
  assert.deepEqual(rows.map(r => r.id), ['standard', 'private-only', 'extra']);
  assert.equal(rows[0].model, 'a');
  assert.equal(rows[0].fallback, 'b');
  assert.equal(rows[1].model, 'c');
  assert.ok(rows.every(r => r.source === 'gateway-tiers' && r.slot === null));
  assert.deepEqual(tierPatch(rows[0], 'x', 'y'), { capability_tiers: { standard: { model: 'x', fallback: 'y' } } });
  assert.equal(readTiers(routing({ tiers: { 'deep-coding': 'z' } }))[0].model, 'z');
});

test('model choices keep configured ids that are not in the catalog', () => {
  const models: ModelInfo[] = [{ id: 'a', label: 'A' }];
  assert.deepEqual(modelChoices(models, ['a', 'zz', '']), [{ id: 'a', label: 'A' }, { id: 'zz', label: 'zz' }]);
});

test('provider rows: healthy, resting with countdown and reason, disconnected', () => {
  const now = 1_000_000_000_000;
  const providers = readProviders({ providers: [
    { id: 'ollama', name: 'Ollama (Local)', configured: true, connected: true, detail: '3 local models' },
    { id: 'anthropic', name: 'Anthropic', configured: true, connected: true },
    { id: 'openai', name: 'OpenAI', configured: false, connected: false },
    { id: 'gemini', name: 'Gemini', configured: true, connected: false },
  ] });
  const rests = readRests({ rests: [
    { provider_key: 'anthropic', reason: 'rate_limited', streak: 2, until: now / 1000 + 125, updated_at: 1 },
    { provider_key: 'ollama', reason: 'timeout', streak: 1, until: now / 1000 - 5, updated_at: 1 },
  ] });
  const tel = readTelemetryStats({ ledger: { window_days: 1, total_estimated_cost_usd: 0.5, models: [
    { provider: 'anthropic', calls: 10, avg_latency_ms: 1000, rate_limit_hits: 2, total_cost_usd: 0.4 },
    { provider: 'anthropic', calls: 30, avg_latency_ms: 2000, rate_limit_hits: 1, total_cost_usd: 0.1 },
  ] } });
  assert.equal(tel.totalCostUsd, 0.5);
  assert.deepEqual(tel.stats, [{ provider: 'anthropic', calls: 40, errors: 3, avgLatencyMs: 1750, costUsd: 0.5 }]);
  const rows = providerRows(providers, rests, tel.stats, now);
  const by = Object.fromEntries(rows.map(r => [r.id, r]));
  assert.equal(by.ollama.health, 'healthy', 'expired rest is ignored');
  assert.equal(by.anthropic.health, 'resting');
  assert.equal(by.anthropic.statusLabel, 'Resting · 2m 05s');
  assert.equal(by.anthropic.restReason, 'rate limited');
  assert.equal(by.anthropic.errors, 3);
  assert.equal(by.anthropic.avgLatencyMs, 1750);
  assert.equal(by.openai.statusLabel, 'Not configured');
  assert.equal(by.gemini.statusLabel, 'Disconnected');
  assert.equal(by.ollama.errors, null);
});

test('resting model keys such as provider:model match their provider, and unknown keys get a row', () => {
  const now = 0;
  const rows = providerRows(readProviders({ providers: [{ id: 'openrouter', configured: true, connected: true }] }),
    readRests({ rests: [{ provider_key: 'openrouter:some/model', reason: 'credits', until: 30 }, { provider_key: 'grok', reason: 'x', until: 10 }] }), [], now);
  assert.equal(rows.find(r => r.id === 'openrouter')?.health, 'resting');
  assert.equal(rows.find(r => r.id === 'grok')?.statusLabel, 'Resting · 10s');
});

test('countdown formats seconds, minutes and hours', () => {
  assert.equal(countdown(9.2), '10s');
  assert.equal(countdown(61), '1m 01s');
  assert.equal(countdown(3720), '1h 02m');
  assert.equal(countdown(-5), '0s');
});

test('budgets: parsing, formatting, business summary and allowances', () => {
  assert.equal(parseBudget(' 5 '), 5);
  assert.equal(parseBudget('$1.239'), 1.24);
  assert.equal(parseBudget('0'), 0);
  assert.equal(parseBudget('-1'), null);
  assert.equal(parseBudget('abc'), null);
  assert.equal(parseBudget(''), null);
  assert.equal(usd(null), '—');
  assert.equal(usd(2), '$2.00');
  assert.equal(usd(0.0042), '$0.0042');
  assert.deepEqual(readBusinessBudgets({ budgets: { daily_cap_usd: 10, daily_spent_usd: 1.5, daily_remaining_usd: 8.5, lifetime_spent_usd: 20 } }),
    { dailyCapUsd: 10, dailySpentUsd: 1.5, dailyRemainingUsd: 8.5, lifetimeSpentUsd: 20 });
  assert.equal(readBusinessBudgets({ budgets: {} }), null);
  const models: ModelInfo[] = [
    { id: 'a', label: 'a', provider: 'p', usage: { remaining_percent: 40 } },
    { id: 'b', label: 'b', provider: 'p', usage: { remaining_percent: 25, resets_at: 'soon' } },
    { id: 'c', label: 'c', provider: 'q' },
  ];
  assert.deepEqual(providerAllowances(models), [{ provider: 'p', remainingPercent: 25, resetsAt: 'soon' }]);
});

test('hard-block / force-local indicator follows spend vs caps and governor overrides', () => {
  const eff = (spend: number, extra: Record<string, unknown> = {}) => readEfficiency({ cloud_spend_24h_usd: spend, ...extra });
  assert.equal(enforcement(routing({ daily_cloud_budget_usd: 5, autonomous_cloud_budget_usd: 1.5 }), eff(0.2)).active, false);
  const over = enforcement(routing({ daily_cloud_budget_usd: 5, autonomous_cloud_budget_usd: 1.5 }), eff(5));
  assert.equal(over.active, true);
  assert.equal(over.label, 'Hard-block / force-local active');
  assert.equal(over.reasons.length, 2);
  const forced = enforcement(routing({ daily_cloud_budget_usd: 50 }), eff(0.1, { autonomous_route_preview: { override: true, target: 'local', reason: 'overnight_local_first' } }));
  assert.equal(forced.active, true);
  assert.match(forced.reasons[0], /overnight local first/);
  assert.equal(enforcement(routing({ daily_cloud_budget_usd: 0 }), eff(3)).active, false, 'a zero cap means no cap');
});

const run = (id: string, status: string, created = 100): GatewayRunRecord => ({ run_id: id, request_id: id, session_id: 's', status, prompt: 'Do ' + id, created_at: created, started_at: null, completed_at: null, error: '', result: {} });
const sub = (id: string, status: string, started = 200, canStop?: boolean): SubagentRun => ({ agentId: id, role: 'worker', title: 'Sub ' + id, status, steps: 0, startedAt: started, finishedAt: null, controlRevision: 0, controlState: '', deliveryIncomplete: false, progress: [], ...(canStop === undefined ? {} : { canStop }) });

test('jobs table merges queued/active runs and running subagents, newest first', () => {
  const rows = jobRows([run('r1', 'queued', 100), run('r2', 'completed', 300), run('r3', 'running', 400)], [sub('s1', 'running', 250), sub('s2', 'stopped'), sub('s3', 'running', 500, false)]);
  assert.deepEqual(rows.map(r => r.key), ['subagent:s3', 'run:r3', 'subagent:s1', 'run:r1']);
  assert.equal(rows[0].canControl, false);
  assert.equal(rows[2].kind, 'subagent');
  assert.equal(isActiveRun('in_progress'), true);
  assert.equal(isActiveRun('failed'), false);
  assert.deepEqual(jobRows([], []), []);
});

test('ago handles epoch seconds and milliseconds', () => {
  const now = 1_700_000_000_000;
  assert.equal(ago(1_700_000_000 - 30, now), '30s');
  assert.equal(ago(1_700_000_000_000 - 5 * 60_000, now), '5m');
  assert.equal(ago(null, now), '');
});
