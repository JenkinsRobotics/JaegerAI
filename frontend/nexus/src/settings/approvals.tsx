import { useCallback, useEffect, useState, type FormEvent } from 'react';
import type {
  ApprovalHistoryResult,
  AutoReviewTestResult,
  ExecutionModeState,
  UnattendedApprovalPolicy,
} from '../gateway/types';
import type { TabProps } from './shared';

function errorMessage(err: unknown, fallback: string): string {
  if (err instanceof Error && err.message.trim()) return err.message.trim();
  return fallback;
}

function formatTime(ts: number | null): string {
  if (!ts) return '—';
  const ms = ts > 1e12 ? ts : ts * 1000;
  try {
    return new Date(ms).toLocaleString();
  } catch {
    return String(ts);
  }
}

export default function Page({ gateway, open }: TabProps) {
  const [state, setState] = useState<ExecutionModeState | null>(null);
  const [history, setHistory] = useState<ApprovalHistoryResult>({ approvals: [], autoReviewDecisions: [] });
  const [historyFilter, setHistoryFilter] = useState<'all' | 'approved' | 'denied'>('all');
  const [loading, setLoading] = useState(true);
  const [savingMode, setSavingMode] = useState(false);
  const [savingAutoReview, setSavingAutoReview] = useState(false);
  const [testing, setTesting] = useState(false);
  const [notice, setNotice] = useState('');
  const [error, setError] = useState('');

  const [enabled, setEnabled] = useState(false);
  const [minConfidence, setMinConfidence] = useState('0.72');
  const [taintedConfidence, setTaintedConfidence] = useState('0.95');
  const [unattendedPolicy, setUnattendedPolicy] = useState<UnattendedApprovalPolicy>('ask');
  const [deciderId, setDeciderId] = useState('');

  const [testTool, setTestTool] = useState('shell');
  const [testTier, setTestTier] = useState('write_local');
  const [testArgs, setTestArgs] = useState('{"command": "git status"}');
  const [testPrompt, setTestPrompt] = useState('Check repository status');
  const [testTainted, setTestTainted] = useState(false);
  const [testUnattended, setTestUnattended] = useState(false);
  const [testResult, setTestResult] = useState<AutoReviewTestResult | null>(null);

  const available = Boolean(gateway.getExecutionMode && gateway.updateExecutionMode);

  const syncForm = useCallback((next: ExecutionModeState) => {
    setState(next);
    setEnabled(next.autoReview.enabled);
    setMinConfidence(String(next.autoReview.minConfidence));
    setTaintedConfidence(String(next.autoReview.taintedConfidence));
    setUnattendedPolicy(next.autoReview.unattendedPolicy);
    setDeciderId(next.autoReview.deciderId);
  }, []);

  const loadHistory = useCallback(async (filter: 'all' | 'approved' | 'denied') => {
    if (!gateway.getApprovalHistory) return;
    const status = filter === 'all' ? undefined : filter;
    const next = await gateway.getApprovalHistory({ limit: 50, status });
    setHistory(next);
  }, [gateway]);

  const refresh = useCallback(async () => {
    if (!gateway.getExecutionMode) {
      setLoading(false);
      return;
    }
    setLoading(true);
    setError('');
    try {
      const modeState = await gateway.getExecutionMode();
      syncForm(modeState);
      await loadHistory(historyFilter).catch(() => {});
    } catch (err) {
      setError(errorMessage(err, 'Failed to load approval settings.'));
    } finally {
      setLoading(false);
    }
  }, [gateway, historyFilter, loadHistory, syncForm]);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  async function handleSelectMode(modeId: string) {
    if (!gateway.updateExecutionMode || !modeId || state?.autonomyMode === modeId) return;
    setSavingMode(true);
    setError('');
    setNotice('');
    try {
      const updated = await gateway.updateExecutionMode({ autonomyMode: modeId });
      syncForm(updated);
      setNotice('Approval mode updated to ' + updated.autonomyMode + '.');
    } catch (err) {
      setError(errorMessage(err, 'Failed to update approval mode.'));
    } finally {
      setSavingMode(false);
    }
  }

  async function handleSaveAutoReview(e: FormEvent) {
    e.preventDefault();
    if (!gateway.updateExecutionMode) return;
    const minVal = Number(minConfidence);
    const taintedVal = Number(taintedConfidence);
    if (!Number.isFinite(minVal) || minVal < 0.5 || minVal > 0.99) {
      setError('Min confidence must be between 0.50 and 0.99.');
      return;
    }
    if (!Number.isFinite(taintedVal) || taintedVal < 0.75 || taintedVal > 0.99) {
      setError('Tainted confidence must be between 0.75 and 0.99.');
      return;
    }
    setSavingAutoReview(true);
    setError('');
    setNotice('');
    try {
      const updated = await gateway.updateExecutionMode({
        autoReview: {
          enabled,
          minConfidence: minVal,
          taintedConfidence: Math.max(minVal, taintedVal),
          unattendedPolicy,
          deciderId: deciderId.trim(),
        },
      });
      syncForm(updated);
      setNotice('Saved Auto-review and unattended policy.');
    } catch (err) {
      setError(errorMessage(err, 'Failed to save Auto-review policy.'));
    } finally {
      setSavingAutoReview(false);
    }
  }

  async function handleDryRunTest(e: FormEvent) {
    e.preventDefault();
    if (!gateway.testAutoReview) return;
    const toolName = testTool.trim();
    if (!toolName) {
      setError('Tool name is required for a dry-run test.');
      return;
    }
    let parsedArgs: Record<string, unknown> = {};
    const rawArgs = testArgs.trim();
    if (rawArgs) {
      try {
        const parsed: unknown = JSON.parse(rawArgs);
        if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) {
          setError('Arguments must be a JSON object.');
          return;
        }
        parsedArgs = parsed as Record<string, unknown>;
      } catch {
        setError('Arguments must be valid JSON.');
        return;
      }
    }
    setTesting(true);
    setError('');
    setNotice('');
    try {
      const res = await gateway.testAutoReview({
        toolName,
        tier: testTier,
        arguments: parsedArgs,
        ownerPrompt: testPrompt.trim(),
        tainted: testTainted,
        unattended: testUnattended,
      });
      setTestResult(res);
    } catch (err) {
      setError(errorMessage(err, 'Dry-run Auto-review test failed.'));
    } finally {
      setTesting(false);
    }
  }

  if (!available) {
    return (
      <section>
        <h2>Approvals &amp; Auto-review</h2>
        <div className="ns-card">
          <div className="ns-line" role="status">
            This gateway does not expose execution mode and Auto-review controls yet.
          </div>
        </div>
      </section>
    );
  }

  return (
    <>
      <section>
        <h2>Approval mode</h2>
        <p>
          Choose when Jaeger asks for owner approval. Hard safety floors (E-Stop, catastrophic shell commands,
          owner block rules, and external-effect actions) always require owner approval.
        </p>
        {error && <div className="ns-card"><div className="ns-line" role="alert">{error}</div></div>}
        {notice && <div className="ns-card"><div className="ns-line" role="status">{notice}</div></div>}
        <div className="ns-card">
          <div className="ns-line">
            <div>
              <strong>Current mode: {state?.autonomyMode || 'Loading…'}</strong>
              <p>
                Sandbox: {state?.sandbox || '—'} · Profile: {state?.profile || '—'}
                {state?.elevated ? ' · Host access enabled' : ''}
              </p>
            </div>
            <div style={{ display: 'flex', gap: 8 }}>
              <button type="button" onClick={() => open('permissions')}>Permission rules</button>
              <button type="button" disabled={loading} onClick={() => void refresh()}>Refresh</button>
            </div>
          </div>
          {(state?.modes ?? []).map((mode) => {
            const active = state?.autonomyMode === mode.id;
            return (
              <div className="ns-line" key={mode.id}>
                <div>
                  <strong>{mode.label}</strong>
                  <p>{mode.description}</p>
                </div>
                <button
                  type="button"
                  aria-current={active || undefined}
                  disabled={savingMode || active || mode.disabled}
                  onClick={() => void handleSelectMode(mode.id)}
                >
                  {active ? 'Active' : mode.disabled ? 'Unavailable' : savingMode ? 'Saving…' : 'Use mode'}
                </button>
              </div>
            );
          })}
        </div>
      </section>

      <section>
        <h2>Local JEV Auto-review &amp; unattended policy</h2>
        <p>
          Fast local semantic review scores safe, reversible actions without cloud calls. Fails closed to asking
          on low confidence, scorer errors, tainted turns, or Ask-on-write mode.
        </p>
        <form className="ns-card" onSubmit={handleSaveAutoReview}>
          <div className="ns-line">
            <div>
              <strong>Enable local Auto-review</strong>
              <p>Automatically approve high-confidence local tool calls outside strict Ask-on-write mode.</p>
            </div>
            <input
              type="checkbox"
              aria-label="Enable local Auto-review"
              checked={enabled}
              onChange={(e) => setEnabled(e.target.checked)}
            />
          </div>
          <div className="ns-line">
            <div>
              <strong>Unattended policy</strong>
              <p>Behavior when a routine or background run needs approval with no owner UI connected.</p>
            </div>
            <select
              aria-label="Unattended policy"
              value={unattendedPolicy}
              onChange={(e) => setUnattendedPolicy(e.target.value as UnattendedApprovalPolicy)}
            >
              <option value="ask">Ask owner (wait for UI)</option>
              <option value="auto_review">Run local Auto-review</option>
              <option value="deny">Deny immediately</option>
            </select>
          </div>
          <div className="ns-line">
            <div>
              <strong>Confidence thresholds</strong>
              <p>Minimum score (0.50–0.99) and stricter floor when untrusted content was read (0.75–0.99).</p>
            </div>
            <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', alignItems: 'center' }}>
              <label style={{ display: 'flex', gap: 6, alignItems: 'center' }}>
                <small>Normal</small>
                <input
                  type="number"
                  step="0.01"
                  min="0.50"
                  max="0.99"
                  aria-label="Min confidence"
                  style={{ width: 84 }}
                  value={minConfidence}
                  onChange={(e) => setMinConfidence(e.target.value)}
                />
              </label>
              <label style={{ display: 'flex', gap: 6, alignItems: 'center' }}>
                <small>Tainted</small>
                <input
                  type="number"
                  step="0.01"
                  min="0.75"
                  max="0.99"
                  aria-label="Tainted confidence"
                  style={{ width: 84 }}
                  value={taintedConfidence}
                  onChange={(e) => setTaintedConfidence(e.target.value)}
                />
              </label>
            </div>
          </div>
          <div className="ns-line">
            <div>
              <strong>Decider ID (optional)</strong>
              <p>Override the local JEV scorer profile used for Auto-review.</p>
            </div>
            <input
              type="text"
              placeholder="default"
              aria-label="Decider ID"
              value={deciderId}
              onChange={(e) => setDeciderId(e.target.value)}
            />
          </div>
          <div className="ns-line">
            <div>
              <small>Changes persist to gateway execution_mode.json and emit approval.policy_changed.</small>
            </div>
            <button type="submit" disabled={savingAutoReview}>
              {savingAutoReview ? 'Saving…' : 'Save Auto-review policy'}
            </button>
          </div>
        </form>
      </section>

      {gateway.testAutoReview && (
        <section>
          <h2>Dry-run Auto-review test</h2>
          <p>Evaluate a hypothetical tool call against your live policy without executing it or mutating history.</p>
          <form className="ns-card" onSubmit={handleDryRunTest}>
            <div className="ns-line">
              <div>
                <strong>Tool &amp; tier</strong>
                <p>External-effect tools and catastrophic shell commands are always blocked from auto-approval.</p>
              </div>
              <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
                <input
                  type="text"
                  aria-label="Test tool name"
                  placeholder="shell"
                  value={testTool}
                  onChange={(e) => setTestTool(e.target.value)}
                />
                <select aria-label="Test tool tier" value={testTier} onChange={(e) => setTestTier(e.target.value)}>
                  <option value="write_local">write_local</option>
                  <option value="read_only">read_only</option>
                  <option value="external_effect">external_effect</option>
                </select>
              </div>
            </div>
            <div className="ns-line">
              <div style={{ flex: '1 1 240px' }}>
                <strong>Arguments (JSON)</strong>
                <textarea
                  aria-label="Test arguments JSON"
                  rows={2}
                  style={{ width: '100%', marginTop: 6 }}
                  value={testArgs}
                  onChange={(e) => setTestArgs(e.target.value)}
                />
              </div>
            </div>
            <div className="ns-line">
              <div style={{ flex: '1 1 240px' }}>
                <strong>Owner prompt</strong>
                <input
                  type="text"
                  aria-label="Test owner prompt"
                  style={{ width: '100%', marginTop: 6 }}
                  value={testPrompt}
                  onChange={(e) => setTestPrompt(e.target.value)}
                />
              </div>
            </div>
            <div className="ns-line">
              <div style={{ display: 'flex', gap: 16, flexWrap: 'wrap' }}>
                <label style={{ display: 'flex', gap: 6, alignItems: 'center' }}>
                  <input type="checkbox" checked={testTainted} onChange={(e) => setTestTainted(e.target.checked)} />
                  <span>Tainted turn</span>
                </label>
                <label style={{ display: 'flex', gap: 6, alignItems: 'center' }}>
                  <input type="checkbox" checked={testUnattended} onChange={(e) => setTestUnattended(e.target.checked)} />
                  <span>Unattended</span>
                </label>
              </div>
              <button type="submit" disabled={testing}>
                {testing ? 'Testing…' : 'Run dry-run test'}
              </button>
            </div>
            {testResult && (
              <div className="ns-line" role="status">
                <div>
                  <strong>{testResult.approved ? 'Would auto-approve' : 'Requires owner approval'}</strong>
                  <p>
                    Reason: {testResult.reason || '—'}
                    {testResult.decision?.mode ? ' · Effective mode: ' + testResult.decision.mode : ''}
                  </p>
                </div>
              </div>
            )}
          </form>
        </section>
      )}

      {gateway.getApprovalHistory && (
        <section>
          <h2>Approval &amp; Auto-review history</h2>
          <div className="ns-card">
            <div className="ns-line">
              <div>
                <strong>Recent decisions</strong>
                <p>
                  {history.autoReviewDecisions.length} Auto-review decision(s) · {history.approvals.length} resolved owner approval(s)
                </p>
              </div>
              <div style={{ display: 'flex', gap: 8 }}>
                <select
                  aria-label="Filter owner approval status"
                  value={historyFilter}
                  onChange={(e) => {
                    const next = e.target.value as 'all' | 'approved' | 'denied';
                    setHistoryFilter(next);
                    void loadHistory(next).catch(() => {});
                  }}
                >
                  <option value="all">All statuses</option>
                  <option value="approved">Approved</option>
                  <option value="denied">Denied</option>
                </select>
                <button type="button" onClick={() => void loadHistory(historyFilter).catch(() => {})}>
                  Refresh
                </button>
              </div>
            </div>
            {history.autoReviewDecisions.length === 0 && history.approvals.length === 0 && (
              <div className="ns-line">
                <p>No Auto-review or resolved owner approvals recorded yet.</p>
              </div>
            )}
            {history.autoReviewDecisions.map((d) => (
              <div className="ns-line" key={d.reviewId}>
                <div>
                  <strong>
                    {d.toolName} · {d.approved ? 'Auto-approved' : 'Requires owner'}
                  </strong>
                  <p>
                    {d.reason} · mode: {d.mode || '—'}
                    {d.tainted ? ' · tainted' : ''}
                    {d.unattended ? ' · unattended' : ''}
                  </p>
                  {d.argumentsPreview && <small>{d.argumentsPreview}</small>}
                </div>
                <small>{formatTime(d.timestamp)}</small>
              </div>
            ))}
            {history.approvals.map((a) => (
              <div className="ns-line" key={a.approvalId}>
                <div>
                  <strong>
                    {a.toolName} · Owner {a.status}
                  </strong>
                  <p>{a.reason || a.sessionId || 'Owner decision'}</p>
                  {a.argumentsPreview && <small>{a.argumentsPreview}</small>}
                </div>
                <small>{formatTime(a.resolvedAt ?? a.createdAt)}</small>
              </div>
            ))}
          </div>
        </section>
      )}
    </>
  );
}
