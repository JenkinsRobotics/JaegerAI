// Control Plane: one compact settings page with capability tiers & routing, provider health & cooldowns,
// budgets & spend, and active background jobs. All backend access goes through the gateway client.
import { useCallback, useEffect, useRef, useState } from 'react';
import type { Gateway, GatewayRunRecord, ModelInfo, RoutingInfo, SubagentRun } from '../gateway/types.ts';
import type { TabProps } from './shared';
import {
  ROUTING_MODES, ago, enforcement, errorText, jobRows, modelChoices, parseBudget, providerAllowances, providerRows,
  readBusinessBudgets, readEfficiency, readProviders, readRests, readTelemetryStats, readTiers, routingMode, tierPatch, usd,
  type BusinessBudgets, type Efficiency, type JobRow, type ProviderInfo, type ProviderRest, type ProviderStat, type RoutingMode, type TierRow,
} from './control-plane-model.ts';

const REFRESH_MS = 15000;

type Loaded<T> = { value: T; error: string };
type Snapshot = {
  routing: Loaded<RoutingInfo | undefined>;
  models: Loaded<ModelInfo[]>;
  providers: Loaded<ProviderInfo[]>;
  rests: Loaded<ProviderRest[]>;
  telemetry: Loaded<{ stats: ProviderStat[]; totalCostUsd: number | null; windowDays: number | null }>;
  efficiency: Loaded<Efficiency | null>;
  business: Loaded<BusinessBudgets | null>;
  runs: Loaded<GatewayRunRecord[]>;
  subagents: Loaded<SubagentRun[]>;
  at: number;
};

async function settle<T, U>(load: (() => Promise<T>) | undefined, map: (v: T) => U, empty: U, missing: string): Promise<Loaded<U>> {
  if (!load) return { value: empty, error: missing };
  try { return { value: map(await load()), error: '' }; }
  catch (e) { return { value: empty, error: errorText(e, 'Request failed') }; }
}

function State({ loading, error, empty, emptyText }: { loading: boolean; error: string; empty: boolean; emptyText: string }) {
  if (error) return <div className="ns-line" role="alert">{error}</div>;
  if (loading) return <div className="ns-line" role="status">Loading…</div>;
  if (empty) return <div className="ns-line"><small>{emptyText}</small></div>;
  return null;
}

export default function ControlPlane({ gateway }: TabProps) {
  const [snap, setSnap] = useState<Snapshot>();
  const [loading, setLoading] = useState(true);
  const [now, setNow] = useState(() => Date.now());
  const [busy, setBusy] = useState('');
  const [notice, setNotice] = useState('');
  const [actionError, setActionError] = useState('');
  const seq = useRef(0);

  const refresh = useCallback(async () => {
    const mine = ++seq.current;
    const g: Gateway = gateway;
    const [routing, models, providers, rests, telemetry, efficiency, business, runs, subagents] = await Promise.all([
      settle(() => g.getRouting(), v => v, undefined, 'Routing is unavailable.'),
      settle(() => g.listModels(), v => v, [] as ModelInfo[], 'Model catalog is unavailable.'),
      settle(g.getModelProviders && (() => g.getModelProviders!()), readProviders, [] as ProviderInfo[], 'This gateway does not report providers.'),
      settle(g.getModelRests && (() => g.getModelRests!()), readRests, [] as ProviderRest[], 'This gateway does not report provider cooldowns.'),
      settle(g.getModelTelemetry && (() => g.getModelTelemetry!(1)), readTelemetryStats, { stats: [] as ProviderStat[], totalCostUsd: null, windowDays: null }, 'This gateway does not report telemetry.'),
      settle(g.getSystemEfficiency && (() => g.getSystemEfficiency!()), readEfficiency, null, 'This gateway does not report spend.'),
      settle(g.getBusinessTeam && (() => g.getBusinessTeam!()), readBusinessBudgets, null, 'This gateway does not report team budgets.'),
      settle(g.listRuns && (() => g.listRuns!({ limit: 100 })), v => v, [] as GatewayRunRecord[], 'This gateway does not list runs.'),
      settle(g.listSubagents && (() => g.listSubagents!()), v => v, [] as SubagentRun[], 'This gateway does not list subagents.'),
    ]);
    if (mine !== seq.current) return;
    setSnap({ routing, models, providers, rests, telemetry, efficiency, business, runs, subagents, at: Date.now() });
    setLoading(false);
    setNow(Date.now());
  }, [gateway]);

  useEffect(() => {
    void refresh();
    const poll = window.setInterval(() => { if (document.visibilityState !== 'hidden') void refresh(); }, REFRESH_MS);
    const tick = window.setInterval(() => setNow(Date.now()), 1000);
    const onVisible = () => { if (document.visibilityState === 'visible') void refresh(); };
    document.addEventListener('visibilitychange', onVisible);
    return () => { window.clearInterval(poll); window.clearInterval(tick); document.removeEventListener('visibilitychange', onVisible); };
  }, [refresh]);

  async function act(key: string, work: () => Promise<string>) {
    if (busy) return;
    setBusy(key); setNotice(''); setActionError('');
    try { setNotice(await work()); await refresh(); }
    catch (e) { setActionError(errorText(e, 'The change was not saved.')); }
    finally { setBusy(''); }
  }

  const routing = snap?.routing.value;
  const models = snap?.models.value ?? [];
  const tiers = readTiers(routing);
  const mode = routingMode(routing);

  return <div className="ns-cp">
    <section>
      <div className="ns-line">
        <div><strong>Control Plane</strong><small>Routing, provider health, budgets and background jobs in one place. Refreshes every {REFRESH_MS / 1000}s while visible.</small></div>
        <button type="button" onClick={() => void refresh()} disabled={loading}>Refresh</button>
      </div>
      {snap && <div className="ns-line"><small>Updated {new Date(snap.at).toLocaleTimeString()}</small></div>}
      {notice && <div className="ns-line" role="status">{notice}</div>}
      {actionError && <div className="ns-line" role="alert">{actionError}</div>}
    </section>

    <section>
      <h2>Capability tiers &amp; routing</h2>
      <div className="ns-card">
        <State loading={loading} error={snap?.routing.error ?? ''} empty={!routing} emptyText="No routing settings returned." />
        {routing && <>
          <div className="ns-line">
            <div><strong>Routing mode</strong><small>{mode === 'jev' ? 'JEV decides between local and cloud models per request.' : 'The primary model answers; the fallback is used when it fails.'}</small></div>
            <div role="group" aria-label="Routing mode">
              {ROUTING_MODES.map(m => <button key={m.id} type="button" aria-pressed={mode === m.id} disabled={!!busy || mode === m.id}
                onClick={() => void act('mode', async () => { await gateway.setRouting({ routing_mode: m.id as RoutingMode }); return 'Routing mode set to ' + m.label + '.'; })}>{m.label}</button>)}
            </div>
          </div>
          {tiers[0]?.source === 'slot' && <div className="ns-line"><small>This gateway has no separate capability-tier settings, so each tier edits the routing slot that serves it.</small></div>}
          {tiers.map(t => <TierEditor key={t.id + ':' + t.model + ':' + t.fallback} row={t} models={models} busy={!!busy}
            save={(model, fallback) => act('tier:' + t.id, async () => { await gateway.setRouting(tierPatch(t, model, fallback)); return t.label + ' saved.'; })} />)}
          <div className="ns-line"><small>Fallback model: {routing.fallback || 'none set'}{snap?.models.error ? ' · ' + snap.models.error : ''}</small></div>
        </>}
      </div>
    </section>

    <section>
      <h2>Provider health &amp; cooldowns</h2>
      <div className="ns-card">
        {(() => {
          const rows = providerRows(snap?.providers.value ?? [], snap?.rests.value ?? [], snap?.telemetry.value.stats ?? [], now);
          const errs = [snap?.providers.error, snap?.rests.error, snap?.telemetry.error].filter(Boolean);
          return <>
            {errs.map(e => <div className="ns-line" role="alert" key={e}>{e}</div>)}
            <State loading={loading} error="" empty={!rows.length} emptyText="No providers reported." />
            {rows.map(p => <div className="ns-line" key={p.id} data-health={p.health}>
              <div><strong>{p.name}</strong><small>{[p.restReason && 'Reason: ' + p.restReason, p.detail].filter(Boolean).join(' · ')}</small></div>
              <span>{p.statusLabel}</span>
              <small>Errors {p.errors ?? '—'} · Avg latency {p.avgLatencyMs !== null ? p.avgLatencyMs + ' ms' : '—'}</small>
            </div>)}
          </>;
        })()}
      </div>
    </section>

    <section>
      <h2>Budgets &amp; spend</h2>
      <div className="ns-card">
        <State loading={loading} error={snap?.routing.error ?? ''} empty={!routing} emptyText="No budget settings returned." />
        {routing && <Budgets routing={routing} eff={snap?.efficiency.value ?? null} business={snap?.business.value ?? null}
          telemetryCost={snap?.telemetry.value.totalCostUsd ?? null} windowDays={snap?.telemetry.value.windowDays ?? null}
          allowances={providerAllowances(models)} errors={[snap?.efficiency.error, snap?.business.error].filter((e): e is string => !!e)} busy={!!busy}
          save={(patch, label) => act('budget', async () => { await gateway.setRouting(patch); return label + ' saved.'; })} />}
      </div>
    </section>

    <section>
      <h2>Active background jobs</h2>
      <div className="ns-card">
        {[snap?.runs.error, snap?.subagents.error].filter(Boolean).map(e => <div className="ns-line" role="alert" key={e}>{e}</div>)}
        {(() => {
          const jobs = jobRows(snap?.runs.value ?? [], snap?.subagents.value ?? []);
          return <>
            <State loading={loading} error="" empty={!jobs.length} emptyText="No queued or running jobs." />
            {jobs.map(j => <JobItem key={j.key} job={j} now={now} busy={!!busy} gateway={gateway} act={act} />)}
          </>;
        })()}
      </div>
    </section>
  </div>;
}

function TierEditor({ row, models, busy, save }: { row: TierRow; models: ModelInfo[]; busy: boolean; save: (model: string, fallback?: string) => Promise<void> }) {
  const [model, setModel] = useState(row.model);
  const [fallback, setFallback] = useState(row.fallback);
  const withFallback = row.id === 'standard' || row.source === 'gateway-tiers';
  const dirty = model !== row.model || (withFallback && fallback !== row.fallback);
  const choices = modelChoices(models, [row.model, row.fallback]);
  return <div className="ns-line">
    <div><strong>{row.label}</strong><small>{row.hint}{row.slot ? ' (' + row.slot + ')' : ''}</small></div>
    <select aria-label={row.label + ' model'} value={model} onChange={e => setModel(e.target.value)} disabled={busy}>
      <option value="">Default</option>
      {choices.map(c => <option key={c.id} value={c.id}>{c.label}</option>)}
    </select>
    {withFallback && <select aria-label={row.label + ' fallback'} value={fallback} onChange={e => setFallback(e.target.value)} disabled={busy}>
      <option value="">No fallback</option>
      {choices.map(c => <option key={c.id} value={c.id}>{c.label}</option>)}
    </select>}
    <button type="button" disabled={busy || !dirty} onClick={() => void save(model, withFallback ? fallback : undefined)}>Save</button>
  </div>;
}

function BudgetField({ label, value, busy, save }: { label: string; value: number | null; busy: boolean; save: (n: number) => Promise<void> }) {
  const [text, setText] = useState(value === null ? '' : String(value));
  const parsed = parseBudget(text);
  const dirty = parsed !== null && parsed !== value;
  return <div className="ns-line">
    <div><strong>{label}</strong><small>Current: {usd(value)} per day</small></div>
    <input aria-label={label} inputMode="decimal" value={text} onChange={e => setText(e.target.value)} disabled={busy} style={{ width: '6em' }} />
    <button type="button" disabled={busy || !dirty} onClick={() => parsed !== null && void save(parsed)}>Save</button>
    {text.trim() !== '' && parsed === null && <small role="alert">Enter a dollar amount of 0 or more.</small>}
  </div>;
}

function Budgets({ routing, eff, business, telemetryCost, windowDays, allowances, errors, busy, save }: {
  routing: RoutingInfo; eff: Efficiency | null; business: BusinessBudgets | null; telemetryCost: number | null; windowDays: number | null;
  allowances: { provider: string; remainingPercent: number; resetsAt: string }[]; errors: string[]; busy: boolean;
  save: (patch: Record<string, unknown>, label: string) => Promise<void>;
}) {
  const daily = typeof routing.daily_cloud_budget_usd === 'number' ? routing.daily_cloud_budget_usd : eff?.dailyBudgetUsd ?? null;
  const auto = typeof routing.autonomous_cloud_budget_usd === 'number' ? routing.autonomous_cloud_budget_usd : eff?.autonomousBudgetUsd ?? null;
  const enf = enforcement(routing, eff);
  return <>
    {errors.map(e => <div className="ns-line" role="alert" key={e}>{e}</div>)}
    <div className="ns-line" data-enforcement={enf.active ? 'active' : 'clear'}>
      <div><strong>{enf.label}</strong>{enf.reasons.map(r => <small key={r}>{r}</small>)}</div>
    </div>
    <BudgetField key={'d' + daily} label="Daily cloud budget" value={daily} busy={busy} save={n => save({ daily_cloud_budget_usd: n }, 'Daily cloud budget')} />
    <BudgetField key={'a' + auto} label="Autonomous cloud budget" value={auto} busy={busy} save={n => save({ autonomous_cloud_budget_usd: n }, 'Autonomous cloud budget')} />
    <div className="ns-line"><div><strong>Estimated cloud spend (24h)</strong><small>From the gateway efficiency report</small></div><span>{usd(eff?.cloudSpend24hUsd)}</span></div>
    <div className="ns-line"><div><strong>Estimated model spend{windowDays ? ' (' + windowDays + 'd)' : ''}</strong><small>From model telemetry</small></div><span>{usd(telemetryCost)}</span></div>
    <div className="ns-line"><div><strong>Team budgets</strong><small>{business ? 'Daily cap ' + usd(business.dailyCapUsd) + ' · spent today ' + usd(business.dailySpentUsd) + ' · lifetime ' + usd(business.lifetimeSpentUsd) : 'No team budget summary.'}</small></div>{business && <span>{usd(business.dailyRemainingUsd)} left</span>}</div>
    {allowances.length ? allowances.map(a => <div className="ns-line" key={a.provider}><div><strong>{a.provider} allowance</strong>{a.resetsAt && <small>Resets {a.resetsAt}</small>}</div><span>{Math.round(a.remainingPercent)}% remaining</span></div>)
      : <div className="ns-line"><small>No provider allowance data in the model catalog.</small></div>}
  </>;
}

function JobItem({ job, now, busy, gateway, act }: {
  job: JobRow; now: number; busy: boolean; gateway: Gateway;
  act: (key: string, work: () => Promise<string>) => Promise<void>;
}) {
  const [steer, setSteer] = useState('');
  const age = ago(job.startedAt, now);
  return <div className="ns-line" data-job={job.kind}>
    <div><strong>{job.title}</strong><small>{job.kind === 'run' ? 'Run' : 'Subagent'} · {job.status}{age ? ' · ' + age : ''} · {job.id}</small></div>
    {job.kind === 'run'
      ? <button type="button" disabled={busy || !gateway.cancelRun} onClick={() => void act('cancel:' + job.id, async () => {
          const r = await gateway.cancelRun!(job.id);
          return r.cancelled ? 'Cancelled run ' + job.id + '.' : 'Run ' + job.id + ' was not cancelled (status ' + (r.status || 'unknown') + ').';
        })}>Cancel</button>
      : <>
        <form onSubmit={e => { e.preventDefault(); const m = steer.trim(); if (!m || !gateway.messageSubagent) return; void act('steer:' + job.id, async () => {
          const r = await gateway.messageSubagent!(job.id, m, 'steer'); setSteer('');
          return r.delivered ? 'Steering sent to ' + job.title + '.' : 'Steering was not delivered to ' + job.title + '.';
        }); }} style={{ display: 'flex', gap: 6 }}>
          <input aria-label={'Steer ' + job.title} placeholder="Steer…" value={steer} onChange={e => setSteer(e.target.value)} disabled={busy} />
          <button type="submit" disabled={busy || !steer.trim() || !gateway.messageSubagent}>Send</button>
        </form>
        <button type="button" disabled={busy || !job.canControl || !gateway.stopSubagent} onClick={() => void act('stop:' + job.id, async () => {
          const r = await gateway.stopSubagent!(job.id);
          return r.stopped ? 'Stopped ' + job.title + '.' : 'Stop was not confirmed for ' + job.title + '.';
        })}>Stop</button>
      </>}
  </div>;
}
