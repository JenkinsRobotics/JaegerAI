import { workflowActive } from '../gateway/plugin-pages.ts';
import { useCallback, useEffect, useState, type FormEvent } from 'react';
import type {
  MailStewardActionType,
  MailStewardDiscoveryResult,
  MailStewardLedgerResult,
  MailStewardRunState,
  MailStewardSettings,
} from '../gateway/types';
import {
  MAIL_STEWARD_BOUNDS,
  UNSUPPORTED_CONTROLS,
  buildSettingsDraft,
  deriveAccountSelectionState,
  deriveExecutionModeControl,
  draftToSettingsPatch,
  formatDiscoveryError,
  formatMailStewardError,
  toggleAccountSelection,
  validateMailStewardDraft,
  type AccountDraft,
  type MailStewardSettingsDraft,
  type RuleDraft,
} from './mail-steward-model';
import type { TabProps } from './shared';

function formatTimestamp(iso: string | null | undefined): string {
  if (!iso) return 'Never';
  try {
    return new Date(iso).toLocaleString();
  } catch {
    return iso;
  }
}

export default function Page({ gateway, open }: TabProps) {
  const [settings, setSettings] = useState<MailStewardSettings | null>(null);
  const [runState, setRunState] = useState<MailStewardRunState | null>(null);
  const [ledger, setLedger] = useState<MailStewardLedgerResult | null>(null);
  const [discovery, setDiscovery] = useState<MailStewardDiscoveryResult | null>(null);
  const [discoveryError, setDiscoveryError] = useState('');
  const [discovering, setDiscovering] = useState(false);
  const [draft, setDraft] = useState<MailStewardSettingsDraft | null>(null);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState('');
  const [error, setError] = useState('');

  const [inactive, setInactive] = useState(false);
  const available = Boolean(
    gateway.getMailStewardSettings
      && gateway.getMailStewardStatus
      && gateway.updateMailStewardSettings
      && gateway.disableMailSteward
      && gateway.runMailSteward
      && gateway.listMailStewardLedger,
  );

  const fetchDiscovery = useCallback(async (): Promise<{
    result: MailStewardDiscoveryResult | null;
    errText: string;
  }> => {
    if (!gateway.discoverMailStewardAccounts) {
      return {
        result: null,
        errText: 'Connected account discovery endpoint is not available on this gateway client.',
      };
    }
    try {
      const res = await gateway.discoverMailStewardAccounts();
      if (!res.available) {
        return { result: res, errText: formatDiscoveryError(res.error) };
      }
      return { result: res, errText: '' };
    } catch (err) {
      return {
        result: null,
        errText: formatMailStewardError(err, 'Failed to discover Apple Mail accounts from Jaeger.'),
      };
    }
  }, [gateway]);

  const refresh = useCallback(async () => {
    if (
      !gateway.getMailStewardSettings
      || !gateway.getMailStewardStatus
      || !gateway.listMailStewardLedger
    ) {
      setLoading(false);
      return;
    }
    setLoading(true);
    setError('');
    setDiscoveryError('');
    try {
      const catalog = await gateway.listPlugins?.();
      if (!workflowActive(catalog?.plugins, 'mail-manager')) {
        setInactive(true);
        setDraft(null);
        return;
      }
      setInactive(false);
      const [loadedSettings, statusSnap, ledgerRes, discOutcome] = await Promise.all([
        gateway.getMailStewardSettings(),
        gateway.getMailStewardStatus(),
        gateway.listMailStewardLedger(20),
        fetchDiscovery(),
      ]);
      setSettings(loadedSettings);
      setRunState(statusSnap.state);
      setLedger(ledgerRes);
      setDiscovery(discOutcome.result);
      setDiscoveryError(discOutcome.errText);
      setDraft(buildSettingsDraft(loadedSettings, discOutcome.result));
    } catch (err) {
      setError(formatMailStewardError(err, 'Failed to load Automated Email Management settings.'));
    } finally {
      setLoading(false);
    }
  }, [gateway, fetchDiscovery]);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  async function onRefreshAccounts() {
    if (discovering || busy || !settings) return;
    setDiscovering(true);
    setDiscoveryError('');
    setNotice('');
    try {
      const outcome = await fetchDiscovery();
      setDiscovery(outcome.result);
      setDiscoveryError(outcome.errText);
      if (outcome.result?.available) {
        setDraft((prev) => {
          const baseSettings: MailStewardSettings = prev
            ? {
                ...settings,
                ...draftToSettingsPatch(prev),
              }
            : settings;
          return buildSettingsDraft(baseSettings, outcome.result);
        });
        setNotice(
          `Refreshed connected Apple Mail accounts from Jaeger (${outcome.result.accounts.length} found).`,
        );
      }
    } finally {
      setDiscovering(false);
    }
  }

  async function onToggleEnabled() {
    if (!settings || busy) return;
    setBusy(true);
    setError('');
    setNotice('');
    try {
      if (settings.enabled) {
        if (!gateway.disableMailSteward) throw new Error('Disable endpoint unavailable.');
        const res = await gateway.disableMailSteward();
        setSettings(res.settings);
        setRunState(res.state);
        setDraft(buildSettingsDraft(res.settings, discovery));
        setNotice('Automated Email Management disabled. Worker stopped; saved settings preserved.');
      } else {
        if (!gateway.updateMailStewardSettings) throw new Error('Settings endpoint unavailable.');
        const res = await gateway.updateMailStewardSettings({ enabled: true });
        setSettings(res.settings);
        setRunState(res.state);
        setDraft(buildSettingsDraft(res.settings, discovery));
        setNotice('Automated Email Management enabled in server-validated mode.');
      }
    } catch (err) {
      setError(formatMailStewardError(err, 'Failed to toggle Automated Email Management.'));
    } finally {
      setBusy(false);
    }
  }

  async function onRunPreview() {
    if (!gateway.runMailSteward || busy) return;
    setBusy(true);
    setError('');
    setNotice('');
    try {
      const res = await gateway.runMailSteward();
      setRunState(res.state);
      if (gateway.listMailStewardLedger) {
        const nextLedger = await gateway.listMailStewardLedger(20);
        setLedger(nextLedger);
      }
      if (res.skipped) {
        setNotice(`Run skipped (${res.reason || 'disabled'}).`);
      } else if (res.status === 'held') {
        setNotice(`Cycle held safely (${res.reason || 'live_mail_transport_unverified'}).`);
      } else if (res.ok) {
        setNotice(`Cycle completed (${res.mode || 'read_only'}).`);
      } else {
        setError(res.error || 'Mail Steward cycle failed.');
      }
    } catch (err) {
      setError(formatMailStewardError(err, 'Failed to trigger Mail Steward cycle.'));
    } finally {
      setBusy(false);
    }
  }

  async function onSave(event: FormEvent) {
    event.preventDefault();
    if (!draft || !gateway.updateMailStewardSettings || busy) return;
    const validationError = validateMailStewardDraft(draft);
    if (validationError) {
      setError(validationError);
      setNotice('');
      return;
    }
    setBusy(true);
    setError('');
    setNotice('');
    try {
      const patch = draftToSettingsPatch(draft);
      const res = await gateway.updateMailStewardSettings(patch);
      setSettings(res.settings);
      setRunState(res.state);
      setDraft(buildSettingsDraft(res.settings, discovery));
      setNotice('Settings validated and saved on the gateway.');
    } catch (err) {
      setError(formatMailStewardError(err, 'Gateway rejected the Mail Steward settings update.'));
    } finally {
      setBusy(false);
    }
  }

  function updateAccount(index: number, patch: Partial<AccountDraft>) {
    setDraft((prev) => {
      if (!prev) return prev;
      const accounts = prev.accounts.map((acc, i) => (i === index ? { ...acc, ...patch } : acc));
      return { ...prev, accounts };
    });
  }

  function onToggleAccount(accountId: string, included: boolean) {
    setDraft((prev) => (prev ? toggleAccountSelection(prev, accountId, included) : prev));
  }

  function updateRule(index: number, patch: Partial<RuleDraft>) {
    setDraft((prev) => {
      if (!prev) return prev;
      const rules = prev.rules.map((r, i) => (i === index ? { ...r, ...patch } : r));
      return { ...prev, rules };
    });
  }

  function addRule() {
    setDraft((prev) => {
      if (!prev || prev.accounts.length === 0) return prev;
      const defaultAccount = prev.accounts.find((a) => !a.excluded)?.accountId ?? prev.accounts[0].accountId;
      return {
        ...prev,
        rules: [
          ...prev.rules,
          {
            ruleId: `rule-${prev.rules.length + 1}`,
            accountId: defaultAccount,
            category: '',
            action: 'file',
            destinationMailbox: '',
            enabled: false,
            allowedSourceMailboxes: 'INBOX',
            senderDomains: '',
            senderAddresses: '',
            listIds: '',
            subjectPrefixes: '',
            requiredHeaders: [],
          },
        ],
      };
    });
  }

  function removeRule(index: number) {
    setDraft((prev) => {
      if (!prev) return prev;
      return { ...prev, rules: prev.rules.filter((_, i) => i !== index) };
    });
  }

  if (!available) {
    return (
      <section>
        <h2>Automated Email Management</h2>
        <div className="ns-card">
          <div className="ns-line" role="status">
            Mail Steward gateway endpoints are not available on this connection.
          </div>
        </div>
      </section>
    );
  }

  if (inactive && !loading && !error) {
    return <section>
      <h2>Automated Email Management</h2>
      <div className="ns-card"><div className="ns-line">
        <p role="status">Install and enable Mail Manager in Extensions to manage email here.</p>
        <button type="button" onClick={() => open('plugins')}>Open Plugins</button>
        <button type="button" onClick={() => void refresh()}>Check again</button>
      </div></div>
    </section>;
  }

  if (loading && !draft) {
    return (
      <section>
        <h2>Automated Email Management</h2>
        <div className="ns-card">
          <div className="ns-line" role="status">Loading Mail Steward settings and run state…</div>
        </div>
      </section>
    );
  }

  if (!settings || !draft) {
    return (
      <section>
        <h2>Automated Email Management</h2>
        <div className="ns-card">
          <div className="ns-line" role="alert">
            <div>
              <strong>Unable to load Mail Steward settings</strong>
              <small>{error || 'Owner-local authenticated access is required.'}</small>
            </div>
            <button type="button" onClick={() => void refresh()}>Retry</button>
          </div>
        </div>
      </section>
    );
  }

  const accountView = deriveAccountSelectionState(settings, discovery, discoveryError);
  const modeView = deriveExecutionModeControl(settings);
  const includedDraftCount = draft.accounts.filter((a) => !a.excluded).length;
  const excludedDraftCount = draft.accounts.length - includedDraftCount;

  return (
    <form onSubmit={onSave}>
      {notice && <p role="status" style={{ marginBottom: 12 }}>{notice}</p>}
      {error && <p role="alert" style={{ marginBottom: 12 }}>{error}</p>}

      <section>
        <h2>Status &amp; Run State</h2>
        <p>Gateway-owned Mail Steward runs under Jaeger without requiring an open chat. Disabling stops the worker and preserves saved settings. Enablement is separate from sidebar shortcuts.</p>
        <div className="ns-card">
          <div className="ns-line">
            <div>
              <strong>Add-on Enablement</strong>
              <small>
                {settings.enabled
                  ? `Enabled · Mode: ${settings.execution_mode === 'execute' ? 'Execute' : 'Preview (Read-only)'}`
                  : 'Disabled · Worker stopped; saved configuration preserved'}
              </small>
            </div>
            <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
              <button
                type="button"
                role="switch"
                aria-checked={settings.enabled}
                aria-label={settings.enabled ? 'Disable Automated Email Management' : 'Enable Automated Email Management'}
                disabled={busy}
                onClick={() => void onToggleEnabled()}
              >
                {settings.enabled ? 'Disable' : 'Enable'}
              </button>
              <button type="button" disabled={busy || !settings.enabled || Boolean(runState?.running)} onClick={() => void onRunPreview()}>
                {runState?.running ? 'Running…' : 'Run preview cycle'}
              </button>
              <button type="button" disabled={busy} onClick={() => void refresh()}>
                Refresh
              </button>
            </div>
          </div>

          {runState && (
            <>
              <div className="ns-line">
                <div>
                  <strong>Last Run</strong>
                  <small>
                    Status: {runState.last_run_status} · Runs: {runState.run_count} · Last run: {formatTimestamp(runState.last_run_at)}
                    {runState.last_error ? ` · Reason: ${runState.last_error}` : ''}
                  </small>
                </div>
                <small>
                  VIP source: {runState.vip_available ? 'Available' : 'Unavailable'} · Unresolved unknown: {runState.unresolved_unknown_count}
                </small>
              </div>
              <div className="ns-line">
                <div>
                  <strong>Last Cycle Summary</strong>
                  <small>
                    Evaluated: {runState.last_summary.evaluated} · Planned (read-only): {runState.last_summary.planned_read_only}
                    {' '}· Held: {runState.last_summary.held} · Held (prior unknown): {runState.last_summary.held_prior_unknown}
                    {' '}· Verified moved: {runState.last_summary.verified_moved} · Unknown: {runState.last_summary.unknown}
                    {' '}· Aborted: {runState.last_summary.aborted}
                  </small>
                </div>
              </div>
            </>
          )}
        </div>
      </section>

      <section>
        <h2>Mail Client &amp; Connected Accounts</h2>
        <p>{accountView.defaultScopeLabel}</p>
        <div className="ns-card">
          <div className="ns-line">
            <div>
              <strong>Mail Client</strong>
              <small>Gateway-owned local integration; no browser or external scheduler owns Mail permissions.</small>
            </div>
            <strong>{accountView.clientName}</strong>
          </div>

          <div className="ns-line">
            <div>
              <strong>Connected Account Discovery</strong>
              <small role={discoveryError ? 'alert' : 'status'}>
                {accountView.discoveryReason}
              </small>
            </div>
            <button
              type="button"
              disabled={busy || discovering}
              onClick={() => void onRefreshAccounts()}
            >
              {discovering ? 'Refreshing…' : 'Refresh accounts'}
            </button>
          </div>

          <div className="ns-line">
            <div>
              <strong>Account Selection Scope</strong>
              <small>
                {draft.accounts.length === 0
                  ? 'No Apple Mail accounts discovered or saved yet. No placeholder accounts are created.'
                  : `${includedDraftCount} included · ${excludedDraftCount} excluded (${draft.accountSelectionMode === 'all_connected' ? 'All connected by default' : 'Explicit'})`}
              </small>
            </div>
            <small>{accountView.discoveryAvailable ? 'Live discovery' : 'Discovery unavailable'}</small>
          </div>

          {draft.accounts.map((acc, idx) => (
            <div className="ns-line" key={acc.accountId}>
              <div style={{ display: 'grid', gap: 8, width: '100%' }}>
                <div style={{ display: 'flex', gap: 10, alignItems: 'center', flexWrap: 'wrap', justifyContent: 'space-between' }}>
                  <label style={{ display: 'inline-flex', alignItems: 'center', gap: 8 }}>
                    <input
                      type="checkbox"
                      aria-label={`Include ${acc.accountId}`}
                      checked={!acc.excluded}
                      onChange={(e) => onToggleAccount(acc.accountId, e.target.checked)}
                    />
                    <strong>{acc.accountId}</strong>
                  </label>
                  <small>
                    {acc.excluded ? 'Excluded' : 'Included'}
                    {' · '}
                    {acc.discovered ? 'Connected in Apple Mail' : 'Saved configuration'}
                  </small>
                </div>
                <div style={{ display: 'grid', gap: 6, gridTemplateColumns: 'repeat(auto-fit, minmax(180px, 1fr))' }}>
                  <label>
                    <small>Allowed source mailboxes (CSV)</small>
                    <input
                      aria-label={`Allowed source mailboxes for ${acc.accountId}`}
                      value={acc.allowedSourceMailboxes}
                      placeholder="INBOX"
                      onChange={(e) => updateAccount(idx, { allowedSourceMailboxes: e.target.value })}
                    />
                  </label>
                  <label>
                    <small>Allowed filing destinations (CSV)</small>
                    <input
                      aria-label={`Allowed filing destinations for ${acc.accountId}`}
                      value={acc.allowedFilingDestinations}
                      placeholder="Newsletters, Receipts"
                      onChange={(e) => updateAccount(idx, { allowedFilingDestinations: e.target.value })}
                    />
                  </label>
                  <label>
                    <small>Recoverable Trash mailbox</small>
                    <input
                      aria-label={`Recoverable Trash mailbox for ${acc.accountId}`}
                      value={acc.normalTrashMailbox}
                      placeholder="Deleted Messages / Trash"
                      onChange={(e) => updateAccount(idx, { normalTrashMailbox: e.target.value })}
                    />
                  </label>
                </div>
              </div>
            </div>
          ))}
        </div>
      </section>

      <section>
        <h2>Organization, Protection &amp; Rules</h2>
        <p>Action-required, status, and VIP unread mail stays in Inbox. Suggestions are distinct from authorized actions. No permanent delete, Trash emptying, or cross-account transfer.</p>
        <div className="ns-card">
          <div className="ns-line">
            <div>
              <strong>Account-local filing opt-in</strong>
              <small>Allow authorized rules to file resolvable mail into configured account-local folders.</small>
            </div>
            <input
              type="checkbox"
              aria-label="Account-local filing opt-in"
              checked={draft.filingOptIn}
              onChange={(e) => setDraft({ ...draft, filingOptIn: e.target.checked })}
            />
          </div>

          <div className="ns-line">
            <div>
              <strong>Recoverable marketing Trash opt-in</strong>
              <small>Route confirmed junk and marketing only to the same account&apos;s normal recoverable Trash.</small>
            </div>
            <input
              type="checkbox"
              aria-label="Recoverable marketing Trash opt-in"
              checked={draft.marketingTrashOptIn}
              onChange={(e) => setDraft({ ...draft, marketingTrashOptIn: e.target.checked })}
            />
          </div>

          <div className="ns-line">
            <div>
              <strong>Protected Senders / Apple Mail VIP plist path</strong>
              <small>Optional local VIP plist path used for deterministic VIP protection (never inferred false).</small>
            </div>
            <input
              aria-label="VIP plist path"
              value={draft.vipPlistPath}
              placeholder="Optional local VIP plist path"
              onChange={(e) => setDraft({ ...draft, vipPlistPath: e.target.value })}
            />
          </div>

          <div className="ns-line">
            <div>
              <strong>Rules &amp; Destination Mappings ({draft.rules.length})</strong>
              <small>
                {draft.accounts.length === 0
                  ? 'Discover a connected Apple Mail account before defining account-scoped rules.'
                  : 'Deterministic account-scoped rules mapped to allowed local folders or recoverable Trash.'}
              </small>
            </div>
            <button type="button" disabled={busy || draft.accounts.length === 0} onClick={addRule}>
              Add rule
            </button>
          </div>

          {draft.rules.map((rule, idx) => (
            <div className="ns-line" key={`${rule.ruleId}-${idx}`}>
              <div style={{ display: 'grid', gap: 8, width: '100%' }}>
                <div style={{ display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap' }}>
                  <label style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}>
                    <input
                      type="checkbox"
                      checked={rule.enabled}
                      onChange={(e) => updateRule(idx, { enabled: e.target.checked })}
                    />
                    Enabled
                  </label>
                  <input
                    aria-label={`Rule ID ${idx + 1}`}
                    value={rule.ruleId}
                    placeholder="rule-id"
                    onChange={(e) => updateRule(idx, { ruleId: e.target.value })}
                  />
                  <select
                    aria-label={`Rule account ${idx + 1}`}
                    value={rule.accountId}
                    onChange={(e) => updateRule(idx, { accountId: e.target.value })}
                  >
                    {draft.accounts.map((acc) => (
                      <option key={acc.accountId} value={acc.accountId}>{acc.accountId}</option>
                    ))}
                  </select>
                  <select
                    aria-label={`Rule action ${idx + 1}`}
                    value={rule.action}
                    onChange={(e) => updateRule(idx, { action: e.target.value as MailStewardActionType })}
                  >
                    <option value="file">File to folder</option>
                    <option value="trash">Move to recoverable Trash</option>
                    <option value="hold">Hold (no move)</option>
                  </select>
                  <button type="button" disabled={busy} onClick={() => removeRule(idx)}>Remove</button>
                </div>
                <div style={{ display: 'grid', gap: 6, gridTemplateColumns: 'repeat(auto-fit, minmax(160px, 1fr))' }}>
                  <label>
                    <small>Category</small>
                    <input
                      value={rule.category}
                      placeholder="newsletter"
                      onChange={(e) => updateRule(idx, { category: e.target.value })}
                    />
                  </label>
                  <label>
                    <small>Destination mailbox</small>
                    <input
                      value={rule.destinationMailbox}
                      placeholder="Newsletters"
                      onChange={(e) => updateRule(idx, { destinationMailbox: e.target.value })}
                    />
                  </label>
                  <label>
                    <small>Sender domains (CSV)</small>
                    <input
                      value={rule.senderDomains}
                      placeholder="example.com"
                      onChange={(e) => updateRule(idx, { senderDomains: e.target.value })}
                    />
                  </label>
                  <label>
                    <small>Subject prefixes (CSV)</small>
                    <input
                      value={rule.subjectPrefixes}
                      placeholder="[Weekly]"
                      onChange={(e) => updateRule(idx, { subjectPrefixes: e.target.value })}
                    />
                  </label>
                </div>
              </div>
            </div>
          ))}
        </div>
      </section>

      <section>
        <h2>Cadence, Caps, Mode &amp; Unsubscribe</h2>
        <p>Server-validated bounds enforce bounded work per run and keep Preview (Read-only) active until live gates clear.</p>
        <div className="ns-card">
          <div className="ns-line">
            <div>
              <strong>Cadence (seconds)</strong>
              <small>Interval between gateway scheduler ticks ({MAIL_STEWARD_BOUNDS.minCadenceSeconds}–{MAIL_STEWARD_BOUNDS.maxCadenceSeconds}s).</small>
            </div>
            <input
              type="number"
              min={MAIL_STEWARD_BOUNDS.minCadenceSeconds}
              max={MAIL_STEWARD_BOUNDS.maxCadenceSeconds}
              aria-label="Cadence seconds"
              value={draft.cadenceSeconds}
              onChange={(e) => setDraft({ ...draft, cadenceSeconds: e.target.value })}
            />
          </div>

          <div className="ns-line">
            <div>
              <strong>Max messages per run</strong>
              <small>Upper bound on evaluated messages per cycle ({MAIL_STEWARD_BOUNDS.minMessagesPerRun}–{MAIL_STEWARD_BOUNDS.maxMessagesPerRun}).</small>
            </div>
            <input
              type="number"
              min={MAIL_STEWARD_BOUNDS.minMessagesPerRun}
              max={MAIL_STEWARD_BOUNDS.maxMessagesPerRun}
              aria-label="Max messages per run"
              value={draft.maxMessagesPerRun}
              onChange={(e) => setDraft({ ...draft, maxMessagesPerRun: e.target.value })}
            />
          </div>

          <div className="ns-line">
            <div>
              <strong>Max actions per run</strong>
              <small>Upper bound on moves per cycle ({MAIL_STEWARD_BOUNDS.minActionsPerRun}–{MAIL_STEWARD_BOUNDS.maxActionsPerRun}).</small>
            </div>
            <input
              type="number"
              min={MAIL_STEWARD_BOUNDS.minActionsPerRun}
              max={MAIL_STEWARD_BOUNDS.maxActionsPerRun}
              aria-label="Max actions per run"
              value={draft.maxActionsPerRun}
              onChange={(e) => setDraft({ ...draft, maxActionsPerRun: e.target.value })}
            />
          </div>

          <div className="ns-line">
            <div>
              <strong>Execution Mode (Preview vs Execute)</strong>
              <small>
                {modeView.canExecute
                  ? 'Live TCC, Apple Mail, and pilot gates are verified.'
                  : `Execute mode is locked by server live gates: ${modeView.blockingReasons.join('; ')}`}
              </small>
            </div>
            <select
              aria-label="Execution mode"
              value={draft.executionMode}
              onChange={(e) => setDraft({ ...draft, executionMode: e.target.value as 'read_only' | 'execute' })}
            >
              <option value="read_only">Preview (Read-only — no moves)</option>
              <option value="execute" disabled={!modeView.canExecute}>
                Execute (verified moves){!modeView.canExecute ? ' — locked' : ''}
              </option>
            </select>
          </div>

          <div className="ns-line">
            <div>
              <strong>{UNSUPPORTED_CONTROLS.unsubscribe.label}</strong>
              <small>{UNSUPPORTED_CONTROLS.unsubscribe.reason} Follow-up: {UNSUPPORTED_CONTROLS.unsubscribe.followUp}</small>
            </div>
            <select aria-label="Verified unsubscribe policy" disabled value="off">
              <option value="off">{UNSUPPORTED_CONTROLS.unsubscribe.currentValue}</option>
            </select>
          </div>

          <div className="ns-line">
            <div>
              <strong>{UNSUPPORTED_CONTROLS.localModelBudget.label}</strong>
              <small>{UNSUPPORTED_CONTROLS.localModelBudget.reason} Follow-up: {UNSUPPORTED_CONTROLS.localModelBudget.followUp}</small>
            </div>
            <input aria-label="Local model and inference budget" disabled value={UNSUPPORTED_CONTROLS.localModelBudget.currentValue} />
          </div>

          <div className="ns-line">
            <div>
              <strong>Save Configuration</strong>
              <small>Validates bounds, account references, and recoverable Trash names on the gateway.</small>
            </div>
            <button type="submit" disabled={busy}>
              {busy ? 'Saving…' : 'Save settings'}
            </button>
          </div>
        </div>
      </section>

      <section>
        <h2>Recent Activity Ledger (Privacy-Safe)</h2>
        <p>HTTP ledger omits raw email bodies, subjects, senders, RFC Message-IDs, and mailbox names. Full reconciliation records remain 0600 on disk.</p>
        <div className="ns-card">
          {!ledger || ledger.records.length === 0 ? (
            <div className="ns-line">
              <small>No Mail Steward ledger entries recorded yet.</small>
            </div>
          ) : (
            ledger.records.map((rec, i) => (
              <div className="ns-line" key={`${rec.message_ref}-${rec.timestamp_utc}-${i}`}>
                <div>
                  <strong>{rec.status} · {rec.origin_account}</strong>
                  <small>{rec.message_ref} · Rule: {rec.rule_id || '—'} · Reason: {rec.reason || '—'}</small>
                </div>
                <small>{formatTimestamp(rec.timestamp_utc)}</small>
              </div>
            ))
          )}
        </div>
      </section>
    </form>
  );
}
