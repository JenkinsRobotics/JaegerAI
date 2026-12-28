import { useEffect, useMemo, useState } from 'react';
import { RefreshCw, Search } from 'lucide-react';
import {
  fetchModuleStatus,
  type ModuleStatusRecord,
  type ModuleStatusResponse,
} from '../gateway/moduleStatus.ts';

function healthTone(health: string): 'ok' | 'warn' | 'err' | 'muted' {
  const h = health.toLowerCase();
  if (h === 'healthy') return 'ok';
  if (h === 'degraded' || h === 'stale') return 'warn';
  if (h === 'failing') return 'err';
  return 'muted';
}

export function ModuleStatusTable() {
  const [data, setData] = useState<ModuleStatusResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [query, setQuery] = useState('');
  const [healthFilter, setHealthFilter] = useState<string>('all');
  const [tick, setTick] = useState(0);

  useEffect(() => {
    const ctrl = new AbortController();
    setLoading(true);
    setError(null);
    fetchModuleStatus({ signal: ctrl.signal })
      .then((res) => {
        setData(res);
        setLoading(false);
      })
      .catch((err: unknown) => {
        if (ctrl.signal.aborted) return;
        setError(err instanceof Error ? err.message : 'Unable to load module status');
        setLoading(false);
      });
    return () => ctrl.abort();
  }, [tick]);

  const filtered = useMemo<ModuleStatusRecord[]>(() => {
    if (!data?.modules) return [];
    const q = query.trim().toLowerCase();
    return data.modules.filter((m) => {
      if (healthFilter !== 'all' && m.health.toLowerCase() !== healthFilter) return false;
      if (!q) return true;
      return (
        m.module.toLowerCase().includes(q) ||
        (m.category ?? '').toLowerCase().includes(q) ||
        m.maturity.toLowerCase().includes(q) ||
        m.reasons.some((r) => r.toLowerCase().includes(q))
      );
    });
  }, [data, query, healthFilter]);

  if (loading && !data) {
    return <p className="jg-status-empty">Loading module evidence…</p>;
  }

  if (error) {
    return (
      <div className="jg-status-banner jg-status-banner--warn">
        <span>Module status unavailable: {error}</span>
        <button type="button" className="jg-status-btn" onClick={() => setTick((t) => t + 1)}>
          <RefreshCw size={13} /> Retry
        </button>
      </div>
    );
  }

  if (data && !data.enabled) {
    return (
      <div className="jg-status-banner">
        <div>
          <strong>Evidence-backed module status is off.</strong>
          <p className="jg-status-muted">
            Set <code>{data.flag}=1</code> in the Gateway environment to enable the 40-module health &amp; maturity ledger.
          </p>
        </div>
      </div>
    );
  }

  return (
    <div className="jg-mod-status">
      <div className="jg-mod-summary">
        <span className="jg-mod-pill jg-mod-pill--ok">Healthy: {data?.summary.healthy ?? 0}</span>
        <span className="jg-mod-pill jg-mod-pill--warn">Degraded: {data?.summary.degraded ?? 0}</span>
        <span className="jg-mod-pill jg-mod-pill--err">Failing: {data?.summary.failing ?? 0}</span>
        <span className="jg-mod-pill jg-mod-pill--muted">Disabled: {data?.summary.disabled ?? 0}</span>
        <span className="jg-mod-pill jg-mod-pill--muted">Not installed: {data?.summary.not_installed ?? 0}</span>
        <span className="jg-mod-pill jg-mod-pill--muted">Unknown: {data?.summary.unknown ?? 0}</span>
        <span className="jg-mod-total">{data?.total_modules ?? 0} modules</span>
        <button
          type="button"
          className="jg-status-btn"
          onClick={() => setTick((t) => t + 1)}
          aria-label="Refresh module status"
        >
          <RefreshCw size={13} />
        </button>
      </div>

      <div className="jg-mod-filters">
        <label className="jg-mod-search">
          <Search size={13} />
          <input
            type="search"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Filter modules, category, or reason…"
            aria-label="Filter modules"
          />
        </label>
        <select
          value={healthFilter}
          onChange={(e) => setHealthFilter(e.target.value)}
          aria-label="Filter by health"
          className="jg-mod-select"
        >
          <option value="all">All health states</option>
          <option value="healthy">Healthy</option>
          <option value="degraded">Degraded</option>
          <option value="failing">Failing</option>
          <option value="stale">Stale</option>
          <option value="disabled">Disabled</option>
          <option value="not_installed">Not installed</option>
          <option value="unknown">Unknown</option>
        </select>
      </div>

      <div className="jg-mod-table-wrap">
        <table className="jg-mod-table">
          <thead>
            <tr>
              <th>Module</th>
              <th>Health</th>
              <th>Maturity</th>
              <th>Notes</th>
            </tr>
          </thead>
          <tbody>
            {filtered.length === 0 ? (
              <tr>
                <td colSpan={4} className="jg-status-empty">
                  No modules match the current filter.
                </td>
              </tr>
            ) : (
              filtered.map((m) => (
                <tr key={m.module}>
                  <td>
                    <div className="jg-mod-name">{m.module}</div>
                    {m.category ? <div className="jg-mod-cat">{m.category.replaceAll('_', ' ')}</div> : null}
                  </td>
                  <td>
                    <span className={'jg-mod-pill jg-mod-pill--' + healthTone(m.health)}>
                      {m.health.replaceAll('_', ' ')}
                    </span>
                  </td>
                  <td className="jg-mod-maturity">{m.maturity.replaceAll('_', ' ')}</td>
                  <td className="jg-mod-notes">
                    {m.degraded_by.length > 0 ? (
                      <span>Degraded by: {m.degraded_by.join(', ')}</span>
                    ) : m.reasons.length > 0 ? (
                      <span>{m.reasons[0]}</span>
                    ) : (
                      <span className="jg-status-muted">—</span>
                    )}
                  </td>
                </tr>
              ))
            )}
          </tbody>
        </table>
      </div>
    </div>
  );
}
