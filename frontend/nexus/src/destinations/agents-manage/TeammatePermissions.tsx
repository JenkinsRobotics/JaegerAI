import { useEffect, useState } from 'react';
import {
  updateTeammatePermissions,
  type ApprovalLevel,
  type SendPolicy,
  type TeammateRecord,
} from '../../gateway/agentsManageClient.ts';

export interface TeammatePermissionsProps {
  teammate: TeammateRecord;
  onUpdated: (updated: TeammateRecord) => void;
}

const APPROVAL_OPTIONS: readonly { value: ApprovalLevel; label: string; hint: string }[] = [
  { value: 'ask_on_write', label: 'Ask on write', hint: 'Confirm before editing files or running side effects.' },
  { value: 'auto_accept_edits', label: 'Auto-accept edits', hint: 'Edit workspace files directly; ask before commands.' },
  { value: 'workspace_sandbox', label: 'Workspace sandbox', hint: 'Run commands and edits inside the workspace.' },
  { value: 'full_access', label: 'Full access', hint: 'Full local tool access; sends, pushes and merges still require owner approval.' },
];

export function TeammatePermissions({ teammate, onUpdated }: TeammatePermissionsProps) {
  const [approvalLevel, setApprovalLevel] = useState<ApprovalLevel>(
    (teammate.approval_level as ApprovalLevel) || 'ask_on_write',
  );
  const [sendPolicy, setSendPolicy] = useState<SendPolicy>(
    (teammate.send_policy as SendPolicy) || 'ask',
  );
  const [spendingLimit, setSpendingLimit] = useState<string>(
    teammate.spending_limit_usd != null ? String(teammate.spending_limit_usd) : '',
  );
  const [disabledToolsText, setDisabledToolsText] = useState<string>(
    (teammate.disabled_tools || []).join(', '),
  );
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState('');
  const [error, setError] = useState('');

  useEffect(() => {
    setApprovalLevel(((teammate.approval_level as ApprovalLevel) || 'ask_on_write'));
    setSendPolicy(((teammate.send_policy as SendPolicy) || 'ask'));
    setSpendingLimit(teammate.spending_limit_usd != null ? String(teammate.spending_limit_usd) : '');
    setDisabledToolsText((teammate.disabled_tools || []).join(', '));
    setNotice('');
    setError('');
  }, [teammate.teammate_id, teammate.approval_level, teammate.send_policy, teammate.spending_limit_usd, teammate.disabled_tools]);

  async function handleSave(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError('');
    setNotice('');
    try {
      const disabled_tools = disabledToolsText
        .split(/[\s,]+/)
        .map((t) => t.trim().toLowerCase())
        .filter(Boolean);
      const parsedLimit = spendingLimit.trim() === '' ? null : Number(spendingLimit);
      if (parsedLimit !== null && (!Number.isFinite(parsedLimit) || parsedLimit < 0)) {
        setError('Spending limit must be a non-negative number.');
        setBusy(false);
        return;
      }
      const updated = await updateTeammatePermissions(teammate.teammate_id, {
        approval_level: approvalLevel,
        send_policy: sendPolicy,
        spending_limit_usd: parsedLimit,
        disabled_tools,
      });
      onUpdated(updated);
      setNotice('Permissions saved.');
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : 'Could not update permissions.');
    } finally {
      setBusy(false);
    }
  }

  return (
    <form className="jg-agents-form" onSubmit={(e) => void handleSave(e)} aria-label="Teammate permissions">
      <label>
        Approval level
        <select
          value={approvalLevel}
          disabled={busy}
          onChange={(e) => setApprovalLevel(e.target.value as ApprovalLevel)}
        >
          {APPROVAL_OPTIONS.map((opt) => (
            <option key={opt.value} value={opt.value}>
              {opt.label}
            </option>
          ))}
        </select>
      </label>
      <p className="jg-agents-subtitle">
        {APPROVAL_OPTIONS.find((o) => o.value === approvalLevel)?.hint}
      </p>

      <label>
        External send policy
        <select
          value={sendPolicy}
          disabled={busy}
          onChange={(e) => setSendPolicy(e.target.value as SendPolicy)}
        >
          <option value="ask">Ask before sending</option>
          <option value="allow_connected">Allow connected channels</option>
        </select>
      </label>

      <label>
        Disabled tools (comma-separated)
        <input
          type="text"
          value={disabledToolsText}
          disabled={busy}
          placeholder="e.g. shell_exec, web_fetch"
          onChange={(e) => setDisabledToolsText(e.target.value)}
        />
      </label>

      <label>
        Spending limit (USD, optional)
        <input
          type="number"
          min="0"
          step="0.5"
          value={spendingLimit}
          disabled={busy}
          placeholder="No limit"
          onChange={(e) => setSpendingLimit(e.target.value)}
        />
      </label>

      {error ? <p role="alert">{error}</p> : null}
      {notice ? <p role="status">{notice}</p> : null}

      <div className="jg-agents-actions">
        <button type="submit" className="jg-agents-btn jg-agents-btn-primary" disabled={busy}>
          {busy ? 'Saving…' : 'Save permissions'}
        </button>
      </div>
    </form>
  );
}
