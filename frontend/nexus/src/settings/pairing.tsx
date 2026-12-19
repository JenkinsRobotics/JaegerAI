import { useCallback, useEffect, useState, type FormEvent } from 'react';
import type {
  ChannelApprovedSender,
  ChannelPairingOverview,
  ChannelPairingPolicy,
  ChannelPairingRequest,
} from '../gateway/types';
import type { TabProps } from './shared';

const CHANNELS = [
  'imessage',
  'telegram',
  'discord',
  'slack',
  'matrix',
  'email',
  'webhook',
  'local_log',
] as const;

const POLICY_LABELS: Record<ChannelPairingPolicy, string> = {
  open: 'Open (all senders)',
  pairing: 'DM pairing (code required)',
  allowlist: 'Allowlist only',
};

function errorMessage(err: unknown, fallback: string): string {
  if (err instanceof Error && err.message.trim()) return err.message.trim();
  return fallback;
}

function formatTimestamp(ts: number): string {
  if (!ts || !Number.isFinite(ts)) return '';
  try {
    return new Date(ts * 1000).toLocaleString();
  } catch {
    return '';
  }
}

export default function Page({ gateway }: TabProps) {
  const [overview, setOverview] = useState<ChannelPairingOverview | null>(null);
  const [channelFilter, setChannelFilter] = useState<string>('all');
  const [loading, setLoading] = useState(true);
  const [busyId, setBusyId] = useState('');
  const [notice, setNotice] = useState('');
  const [error, setError] = useState('');

  const [manualCode, setManualCode] = useState('');
  const [manualCodeLabel, setManualCodeLabel] = useState('');

  const [addChannel, setAddChannel] = useState<string>('imessage');
  const [addSenderId, setAddSenderId] = useState('');
  const [addLabel, setAddLabel] = useState('');

  const [senderSearch, setSenderSearch] = useState('');

  const available = Boolean(gateway.getChannelPairing && gateway.setChannelPairingPolicy);

  const refresh = useCallback(async (selectedChannel = channelFilter) => {
    if (!gateway.getChannelPairing) {
      setLoading(false);
      return;
    }
    setLoading(true);
    setError('');
    try {
      const data = await gateway.getChannelPairing(selectedChannel === 'all' ? undefined : selectedChannel);
      setOverview(data);
    } catch (err) {
      setError(errorMessage(err, 'Failed to load channel pairing state.'));
    } finally {
      setLoading(false);
    }
  }, [gateway, channelFilter]);

  useEffect(() => {
    void refresh(channelFilter);
  }, [refresh, channelFilter]);

  async function handlePolicyChange(channel: string, policy: ChannelPairingPolicy) {
    if (!gateway.setChannelPairingPolicy) return;
    setBusyId('pol:' + channel);
    setError('');
    setNotice('');
    try {
      const updated = await gateway.setChannelPairingPolicy(channel, policy);
      setOverview((prev) =>
        prev
          ? {
              ...prev,
              policies: { ...prev.policies, [updated.channel]: updated.policy },
            }
          : prev,
      );
      setNotice('Updated ' + updated.channel + ' policy to ' + updated.policy + '.');
    } catch (err) {
      setError(errorMessage(err, 'Failed to update policy for ' + channel + '.'));
    } finally {
      setBusyId('');
    }
  }

  async function handleApproveCode(code: string, label?: string) {
    const clean = code.trim().toUpperCase();
    if (!clean || !gateway.approveChannelPairing) return;
    setBusyId('app:' + clean);
    setError('');
    setNotice('');
    try {
      const res = await gateway.approveChannelPairing(clean, label?.trim() || undefined);
      setOverview((prev) => {
        if (!prev) return prev;
        const nextPending = prev.pending.filter((r) => r.code !== res.request.code);
        const deduped = prev.approved.filter(
          (a) => !(a.channel === res.approved.channel && a.senderId === res.approved.senderId),
        );
        const nextApproved = [res.approved, ...deduped];
        return {
          ...prev,
          pending: nextPending,
          approved: nextApproved,
          pendingCount: nextPending.length,
          approvedCount: nextApproved.length,
        };
      });
      setNotice('Approved ' + res.approved.senderId + ' on ' + res.approved.channel + '.');
    } catch (err) {
      setError(errorMessage(err, 'Failed to approve pairing code ' + clean + '.'));
    } finally {
      setBusyId('');
    }
  }

  async function handleManualApprove(e: FormEvent) {
    e.preventDefault();
    const clean = manualCode.trim().toUpperCase();
    if (!clean) return;
    await handleApproveCode(clean, manualCodeLabel);
    setManualCode('');
    setManualCodeLabel('');
  }

  async function handleDenyCode(req: ChannelPairingRequest) {
    if (!gateway.denyChannelPairing) return;
    setBusyId('deny:' + req.code);
    setError('');
    setNotice('');
    try {
      await gateway.denyChannelPairing(req.code);
      setOverview((prev) => {
        if (!prev) return prev;
        const nextPending = prev.pending.filter((r) => r.code !== req.code);
        return { ...prev, pending: nextPending, pendingCount: nextPending.length };
      });
      setNotice('Denied pairing code ' + req.code + '.');
    } catch (err) {
      setError(errorMessage(err, 'Failed to deny pairing code ' + req.code + '.'));
    } finally {
      setBusyId('');
    }
  }

  async function handleAddApproved(e: FormEvent) {
    e.preventDefault();
    const senderId = addSenderId.trim();
    if (!senderId || !gateway.addApprovedChannelSender) return;
    setBusyId('__add_approved__');
    setError('');
    setNotice('');
    try {
      const added = await gateway.addApprovedChannelSender({
        channel: addChannel,
        senderId,
        label: addLabel.trim() || undefined,
      });
      setOverview((prev) => {
        if (!prev) return prev;
        const deduped = prev.approved.filter(
          (a) => !(a.channel === added.channel && a.senderId === added.senderId),
        );
        const nextApproved = [added, ...deduped];
        return { ...prev, approved: nextApproved, approvedCount: nextApproved.length };
      });
      setAddSenderId('');
      setAddLabel('');
      setNotice('Approved sender ' + added.senderId + ' on ' + added.channel + '.');
    } catch (err) {
      setError(errorMessage(err, 'Failed to add approved sender.'));
    } finally {
      setBusyId('');
    }
  }

  async function handleRevokeApproved(item: ChannelApprovedSender) {
    if (!gateway.revokeApprovedChannelSender) return;
    const key = 'rev:' + item.channel + ':' + item.senderId;
    setBusyId(key);
    setError('');
    setNotice('');
    try {
      await gateway.revokeApprovedChannelSender(item.channel, item.senderId);
      setOverview((prev) => {
        if (!prev) return prev;
        const nextApproved = prev.approved.filter(
          (a) => !(a.channel === item.channel && a.senderId === item.senderId),
        );
        return { ...prev, approved: nextApproved, approvedCount: nextApproved.length };
      });
      setNotice('Revoked ' + item.senderId + ' on ' + item.channel + '.');
    } catch (err) {
      setError(errorMessage(err, 'Failed to revoke ' + item.senderId + '.'));
    } finally {
      setBusyId('');
    }
  }

  if (!available) {
    return (
      <section>
        <h2>Channel pairing</h2>
        <div className="ns-card">
          <div className="ns-line" role="status">
            This gateway does not expose channel pairing endpoints yet.
          </div>
        </div>
      </section>
    );
  }

  const policies = overview?.policies ?? {};
  const supportedPolicies = overview?.supportedPolicies ?? (['open', 'pairing', 'allowlist'] as ChannelPairingPolicy[]);
  const pending = overview?.pending ?? [];
  const approved = overview?.approved ?? [];
  const needle = senderSearch.trim().toLowerCase();
  const visibleApproved = needle
    ? approved.filter(
        (a) =>
          a.senderId.toLowerCase().includes(needle) ||
          a.channel.toLowerCase().includes(needle) ||
          a.label.toLowerCase().includes(needle),
      )
    : approved;

  return (
    <>
      {error && <p role="alert">{error}</p>}
      {notice && <p role="status">{notice}</p>}

      <section>
        <h2>Channel authorization policies</h2>
        <p>
          Control who can message Jaeger on each channel. <strong>DM pairing</strong> issues a short-lived 8-character
          code to unknown senders until you approve them here.
        </p>
        <div className="ns-card">
          <div className="ns-line">
            <div>
              <strong>Filter by channel</strong>
              <p>Scope pending requests and approved senders below.</p>
            </div>
            <div style={{ display: 'flex', gap: '8px', alignItems: 'center' }}>
              <select
                aria-label="Filter channel"
                value={channelFilter}
                disabled={loading}
                onChange={(e) => setChannelFilter(e.target.value)}
              >
                <option value="all">All channels</option>
                {CHANNELS.map((ch) => (
                  <option key={ch} value={ch}>{ch}</option>
                ))}
              </select>
              <button type="button" disabled={loading} onClick={() => void refresh(channelFilter)}>
                {loading ? 'Refreshing...' : 'Refresh'}
              </button>
            </div>
          </div>

          {CHANNELS.map((ch) => {
            const currentPolicy: ChannelPairingPolicy = policies[ch] ?? 'open';
            const busy = busyId === 'pol:' + ch;
            return (
              <div className="ns-line" key={ch}>
                <div>
                  <strong><code>{ch}</code></strong>
                  <p>{POLICY_LABELS[currentPolicy]}</p>
                </div>
                <select
                  aria-label={'Policy for ' + ch}
                  value={currentPolicy}
                  disabled={busy || loading}
                  onChange={(e) => {
                    const next = e.target.value;
                    if (next === 'open' || next === 'pairing' || next === 'allowlist') {
                      void handlePolicyChange(ch, next);
                    }
                  }}
                >
                  {supportedPolicies.map((pol) => (
                    <option key={pol} value={pol}>{POLICY_LABELS[pol] ?? pol}</option>
                  ))}
                </select>
              </div>
            );
          })}
        </div>
      </section>

      <section>
        <h2>Pending DM pairing codes ({pending.length})</h2>
        <p>Approve a code sent to an unknown DM sender, or paste a pairing code directly.</p>
        <div className="ns-card">
          <form className="ns-line" onSubmit={(e) => void handleManualApprove(e)} style={{ gap: '8px' }}>
            <input
              type="text"
              aria-label="Pairing code"
              placeholder="8-char code (e.g. ABCD2345)"
              value={manualCode}
              disabled={busyId.startsWith('app:')}
              onChange={(e) => setManualCode(e.target.value)}
              style={{ flex: '1 1 160px', textTransform: 'uppercase' }}
              required
            />
            <input
              type="text"
              aria-label="Sender label"
              placeholder="Label (optional)"
              value={manualCodeLabel}
              disabled={busyId.startsWith('app:')}
              onChange={(e) => setManualCodeLabel(e.target.value)}
              style={{ flex: '2 1 160px' }}
            />
            <button type="submit" disabled={busyId.startsWith('app:') || !manualCode.trim()}>
              Approve code
            </button>
          </form>

          {!loading && pending.length === 0 && (
            <div className="ns-line">
              <p>No pending pairing requests.</p>
            </div>
          )}

          {pending.map((req) => {
            const busy = busyId === 'app:' + req.code || busyId === 'deny:' + req.code;
            const expiresText = formatTimestamp(req.expiresAt);
            return (
              <div className="ns-line" key={req.code}>
                <div>
                  <strong><code>{req.code}</code> &middot; {req.channel}</strong>
                  <p>
                    <code>{req.senderId}</code>
                    {req.displayName ? ' (' + req.displayName + ')' : ''}
                  </p>
                  {expiresText && <small>Expires {expiresText}</small>}
                </div>
                <div style={{ display: 'flex', gap: '8px' }}>
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() => void handleApproveCode(req.code, req.displayName)}
                  >
                    {busyId === 'app:' + req.code ? 'Approving...' : 'Approve'}
                  </button>
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() => void handleDenyCode(req)}
                  >
                    {busyId === 'deny:' + req.code ? 'Denying...' : 'Deny'}
                  </button>
                </div>
              </div>
            );
          })}
        </div>
      </section>

      <section>
        <h2>Approved senders ({approved.length})</h2>
        <p>Senders allowed to reach Jaeger when a channel is in DM pairing or allowlist mode.</p>
        <div className="ns-card">
          <form className="ns-line" onSubmit={(e) => void handleAddApproved(e)} style={{ gap: '8px' }}>
            <select
              aria-label="Approved sender channel"
              value={addChannel}
              disabled={busyId === '__add_approved__'}
              onChange={(e) => setAddChannel(e.target.value)}
            >
              {CHANNELS.map((ch) => (
                <option key={ch} value={ch}>{ch}</option>
              ))}
            </select>
            <input
              type="text"
              aria-label="Sender ID"
              placeholder="Sender ID (e.g. +15551234567)"
              value={addSenderId}
              disabled={busyId === '__add_approved__'}
              onChange={(e) => setAddSenderId(e.target.value)}
              style={{ flex: '2 1 180px' }}
              required
            />
            <input
              type="text"
              aria-label="Approved sender label"
              placeholder="Label (optional)"
              value={addLabel}
              disabled={busyId === '__add_approved__'}
              onChange={(e) => setAddLabel(e.target.value)}
              style={{ flex: '1 1 140px' }}
            />
            <button type="submit" disabled={busyId === '__add_approved__' || !addSenderId.trim()}>
              {busyId === '__add_approved__' ? 'Adding...' : 'Add sender'}
            </button>
          </form>

          {approved.length > 0 && (
            <div className="ns-line">
              <input
                type="search"
                aria-label="Filter approved senders"
                placeholder="Filter by sender, channel, or label..."
                value={senderSearch}
                onChange={(e) => setSenderSearch(e.target.value)}
                style={{ width: '100%' }}
              />
            </div>
          )}

          {!loading && visibleApproved.length === 0 && (
            <div className="ns-line">
              <p>{approved.length === 0 ? 'No approved senders yet.' : 'No approved senders match that filter.'}</p>
            </div>
          )}

          {visibleApproved.map((item) => {
            const key = item.channel + ':' + item.senderId;
            const busy = busyId === 'rev:' + key;
            return (
              <div className="ns-line" key={key}>
                <div>
                  <strong><code>{item.channel}</code> &middot; <code>{item.senderId}</code></strong>
                  <p>
                    {item.label ? item.label + ' · ' : ''}via {item.approvedVia}
                  </p>
                </div>
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => void handleRevokeApproved(item)}
                >
                  {busy ? 'Revoking...' : 'Revoke'}
                </button>
              </div>
            );
          })}
        </div>
      </section>
    </>
  );
}
