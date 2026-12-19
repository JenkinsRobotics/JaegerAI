import { useCallback, useEffect, useState, type FormEvent } from 'react';
import type {
  DeliveryLedgerListResult,
  DeliveryObligationStatus,
  GatewayReliabilityStatus,
  RestartDrainResult,
} from '../gateway/types';
import type { TabProps } from './shared';

function errorMessage(err: unknown, fallback: string): string {
  if (err instanceof Error && err.message.trim()) return err.message.trim();
  return fallback;
}

function formatEpoch(sec: number | null | undefined): string {
  if (typeof sec !== 'number' || !Number.isFinite(sec) || sec <= 0) return '—';
  try {
    return new Date(sec * 1000).toLocaleString();
  } catch {
    return String(sec);
  }
}

export default function Page({ gateway }: TabProps) {
  const [status, setStatus] = useState<GatewayReliabilityStatus | null>(null);
  const [ledger, setLedger] = useState<DeliveryLedgerListResult | null>(null);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState('');
  const [error, setError] = useState('');

  const [drainReason, setDrainReason] = useState('owner_webui_drain');
  const [drainTimeout, setDrainTimeout] = useState('30');
  const [lastDrain, setLastDrain] = useState<RestartDrainResult | null>(null);

  const [statusFilter, setStatusFilter] = useState<'' | DeliveryObligationStatus>('');
  const [channelFilter, setChannelFilter] = useState('');
  const [limitFilter, setLimitFilter] = useState('50');
  const [recoverOwner, setRecoverOwner] = useState('');

  const available = Boolean(
    gateway.getReliabilityStatus
      && gateway.requestRestartDrain
      && gateway.cancelRestartDrain
      && gateway.listDeliveryLedger
      && gateway.recoverDeliveryLedger,
  );

  const refresh = useCallback(async () => {
    if (!gateway.getReliabilityStatus || !gateway.listDeliveryLedger) {
      setLoading(false);
      return;
    }
    setLoading(true);
    setError('');
    try {
      const parsedLimit = Math.max(1, Math.min(200, Number(limitFilter) || 50));
      const [rel, led] = await Promise.all([
        gateway.getReliabilityStatus(),
        gateway.listDeliveryLedger({
          status: statusFilter || undefined,
          channel: channelFilter.trim() || undefined,
          limit: parsedLimit,
        }),
      ]);
      setStatus(rel);
      setLedger(led);
    } catch (err) {
      setError(errorMessage(err, 'Failed to load Gateway reliability status.'));
    } finally {
      setLoading(false);
    }
  }, [gateway, statusFilter, channelFilter, limitFilter]);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  async function onDrainSubmit(event: FormEvent) {
    event.preventDefault();
    if (!gateway.requestRestartDrain) return;
    const timeoutVal = Number(drainTimeout);
    if (!Number.isFinite(timeoutVal) || timeoutVal < 0 || timeoutVal > 300) {
      setError('Drain timeout must be a number between 0 and 300 seconds.');
      return;
    }
    setBusy(true);
    setError('');
    setNotice('');
    try {
      const result = await gateway.requestRestartDrain({
        reason: drainReason.trim() || 'owner_webui_drain',
        drain_timeout_seconds: timeoutVal,
      });
      setLastDrain(result);
      setStatus((prev) => (prev ? { ...prev, idle_restart: result.status } : prev));
      if (result.drained) {
        setNotice('Gateway drained cleanly in ' + result.elapsed_seconds.toFixed(2) + 's (' + result.reason + ').');
      } else {
        setNotice('Drain timed out after ' + result.elapsed_seconds.toFixed(2) + 's with active work remaining.');
      }
      await refresh();
    } catch (err) {
      setError(errorMessage(err, 'Failed to request graceful restart drain.'));
    } finally {
      setBusy(false);
    }
  }

  async function onCancelDrain() {
    if (!gateway.cancelRestartDrain) return;
    setBusy(true);
    setError('');
    setNotice('');
    try {
      const res = await gateway.cancelRestartDrain();
      setStatus((prev) => (prev ? { ...prev, idle_restart: res.status } : prev));
      setNotice(res.cancelled ? 'Cancelled idle-restart drain; gateway is accepting work again.' : 'No active drain to cancel.');
      await refresh();
    } catch (err) {
      setError(errorMessage(err, 'Failed to cancel restart drain.'));
    } finally {
      setBusy(false);
    }
  }

  async function onRecoverLedger() {
    if (!gateway.recoverDeliveryLedger) return;
    setBusy(true);
    setError('');
    setNotice('');
    try {
      const res = await gateway.recoverDeliveryLedger(recoverOwner.trim() || undefined);
      setNotice(
        res.recovered > 0
          ? 'Recovered ' + res.recovered + ' in-flight delivery obligation' + (res.recovered === 1 ? '' : 's') + ' back to pending.'
          : 'No in-flight delivery obligations needed recovery.',
      );
      await refresh();
    } catch (err) {
      setError(errorMessage(err, 'Failed to recover in-flight delivery obligations.'));
    } finally {
      setBusy(false);
    }
  }

  if (!available) {
    return (
      <section>
        <h2>Gateway reliability</h2>
        <div className="ns-card">
          <div className="ns-line">
            <div>
              <strong>Unavailable</strong>
              <p>This gateway client does not expose the P1-2 reliability endpoints.</p>
            </div>
          </div>
        </div>
      </section>
    );
  }

  const idle = status?.idle_restart;
  const lock = status?.runtime_lock ?? null;
  const stats = ledger?.stats ?? status?.delivery_ledger;
  const obligations = ledger?.obligations ?? [];
  const activeEntries = idle ? Object.entries(idle.active).filter(([, ids]) => ids.length > 0) : [];

  return (
    <>
      <section>
        <h2>Idle restart &amp; runtime lock</h2>
        <p>
          Owner-local reliability controls for graceful idle-restart draining, single-instance runtime lock
          inspection, and crash-restart delivery ledger recovery.
        </p>
        {error && <div className="ns-card"><div className="ns-line" role="alert">{error}</div></div>}
        {notice && <div className="ns-card"><div className="ns-line" role="status">{notice}</div></div>}
        <div className="ns-card">
          <div className="ns-line">
            <div>
              <strong>
                Coordinator state: {idle ? idle.state + ' · ' + (idle.accepting_work ? 'Accepting work' : 'Draining / paused') : loading ? 'Loading…' : 'Unavailable'}
              </strong>
              <p>
                Active work items: {idle ? idle.active_total : 0}
                {idle?.reason ? ' · Reason: ' + idle.reason : ''}
              </p>
              {activeEntries.length > 0 && (
                <p>
                  {activeEntries.map(([kind, ids]) => kind + ' (' + ids.length + '): ' + ids.join(', ')).join(' · ')}
                </p>
              )}
            </div>
            <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
              <button type="button" disabled={loading || busy} onClick={() => void refresh()}>
                Refresh
              </button>
              <button
                type="button"
                disabled={busy || !idle || idle.state === 'running'}
                onClick={() => void onCancelDrain()}
              >
                Cancel drain
              </button>
            </div>
          </div>

          <div className="ns-line">
            <div>
              <strong>
                Runtime lock: {lock ? 'PID ' + lock.pid + ' on ' + (lock.hostname || 'localhost') : 'No active lock metadata'}
              </strong>
              {lock ? (
                <p>
                  Instance: {lock.instance_id || '—'} · Started: {formatEpoch(lock.started_at)} · State dir: {lock.state_dir || '—'}
                </p>
              ) : (
                <p>No active runtime lock file found in the Gateway state directory.</p>
              )}
            </div>
          </div>

          <form className="ns-line" onSubmit={(e) => void onDrainSubmit(e)} style={{ flexWrap: 'wrap', gap: 8 }}>
            <div style={{ flex: 1, minWidth: 200 }}>
              <strong>Request graceful drain</strong>
              <p>Rejects brand-new turns while waiting for active turns, subagents, and notices to finish (0–300s).</p>
            </div>
            <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', alignItems: 'center' }}>
              <input
                type="text"
                aria-label="Drain reason"
                placeholder="Reason"
                value={drainReason}
                disabled={busy}
                onChange={(e) => setDrainReason(e.target.value)}
                style={{ minWidth: 150 }}
              />
              <input
                type="number"
                aria-label="Drain timeout seconds"
                min={0}
                max={300}
                step={1}
                value={drainTimeout}
                disabled={busy}
                onChange={(e) => setDrainTimeout(e.target.value)}
                style={{ width: 84 }}
              />
              <button type="submit" disabled={busy}>
                {busy ? 'Working…' : 'Drain'}
              </button>
            </div>
          </form>

          {lastDrain && (
            <div className="ns-line">
              <div>
                <strong>
                  Last drain result: {lastDrain.drained ? 'Drained' : lastDrain.timed_out ? 'Timed out' : 'Incomplete'}
                </strong>
                <p>
                  Reason: {lastDrain.reason} · Elapsed: {lastDrain.elapsed_seconds.toFixed(2)}s
                  {Object.values(lastDrain.remaining).some((ids) => ids.length > 0)
                    ? ' · Remaining: ' + Object.entries(lastDrain.remaining)
                        .filter(([, ids]) => ids.length > 0)
                        .map(([k, ids]) => k + '=[' + ids.join(', ') + ']')
                        .join('; ')
                    : ' · Remaining: none'}
                </p>
              </div>
            </div>
          )}
        </div>
      </section>

      <section>
        <h2>Delivery ledger</h2>
        <p>
          Durable SQLite WAL delivery obligations with deduplication, retry backoff, dead-lettering, and crash-restart
          in-flight recovery.
        </p>
        <div className="ns-card">
          <div className="ns-line">
            <div>
              <strong>
                Totals: {stats ? stats.total + ' total' : loading ? 'Loading…' : '0 total'}
              </strong>
              <p>
                Pending: {stats?.pending ?? 0} · In-flight: {stats?.in_flight ?? 0} · Delivered: {stats?.delivered ?? 0} · Dead-letter: {stats?.dead_letter ?? 0}
              </p>
            </div>
            <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', alignItems: 'center' }}>
              <input
                type="text"
                aria-label="Recovery owner filter"
                placeholder="Owner filter (optional)"
                value={recoverOwner}
                disabled={busy}
                onChange={(e) => setRecoverOwner(e.target.value)}
                style={{ minWidth: 160 }}
              />
              <button type="button" disabled={busy} onClick={() => void onRecoverLedger()}>
                Recover in-flight
              </button>
            </div>
          </div>

          <div className="ns-line" style={{ flexWrap: 'wrap', gap: 8 }}>
            <div style={{ flex: 1, minWidth: 180 }}>
              <strong>Filter obligations</strong>
              <p>Narrow ledger entries by status, channel, or limit.</p>
            </div>
            <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', alignItems: 'center' }}>
              <select
                aria-label="Filter by status"
                value={statusFilter}
                disabled={loading || busy}
                onChange={(e) => setStatusFilter(e.target.value as '' | DeliveryObligationStatus)}
              >
                <option value="">All statuses</option>
                <option value="pending">Pending</option>
                <option value="in_flight">In-flight</option>
                <option value="delivered">Delivered</option>
                <option value="dead_letter">Dead-letter</option>
              </select>
              <input
                type="text"
                aria-label="Filter by channel"
                placeholder="Channel (optional)"
                value={channelFilter}
                disabled={loading || busy}
                onChange={(e) => setChannelFilter(e.target.value)}
                style={{ minWidth: 140 }}
              />
              <select
                aria-label="Result limit"
                value={limitFilter}
                disabled={loading || busy}
                onChange={(e) => setLimitFilter(e.target.value)}
              >
                <option value="25">25</option>
                <option value="50">50</option>
                <option value="100">100</option>
                <option value="200">200</option>
              </select>
            </div>
          </div>

          {obligations.length === 0 ? (
            <div className="ns-line">
              <div>
                <strong>No delivery obligations</strong>
                <p>No obligations match the current filter.</p>
              </div>
            </div>
          ) : (
            obligations.map((item) => (
              <div className="ns-line" key={item.obligation_id}>
                <div>
                  <strong>
                    [{item.status}] {item.channel || 'unknown'} → {item.target || '—'} ({item.direction || 'outbound'})
                  </strong>
                  <p>
                    ID: {item.obligation_id} · Attempts: {item.attempt_count}/{item.max_attempts}
                    {item.claimed_by ? ' · Claimed by: ' + item.claimed_by : ''}
                    {item.retry_not_before > 0 ? ' · Retry after: ' + formatEpoch(item.retry_not_before) : ''}
                    {item.delivered_at ? ' · Delivered: ' + formatEpoch(item.delivered_at) : ' · Updated: ' + formatEpoch(item.updated_at)}
                  </p>
                  {item.last_error && <p>Last error: {item.last_error}</p>}
                </div>
              </div>
            ))
          )}
        </div>
      </section>
    </>
  );
}
