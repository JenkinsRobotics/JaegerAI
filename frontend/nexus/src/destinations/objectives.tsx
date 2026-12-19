import React, {useCallback, useEffect, useState} from 'react';
import type {PageProps} from './shared';
import type {
  GateDecisionKind,
  ObjectivePlanResult,
  ObjectiveRollup,
  PermissionTier,
} from '../gateway/types';

const SELECTABLE_TIERS: {id: PermissionTier; label: string; hint: string}[] = [
  {id: 'read_only', label: 'Read-only', hint: 'Inspect files, status, and metrics'},
  {id: 'local_safe', label: 'Local safe', hint: 'Tests, lint, typecheck, dry-run checks'},
  {id: 'workspace_write', label: 'Workspace write', hint: 'Edit files or commit in workspace'},
  {id: 'external_write', label: 'External write', hint: 'Push, PRs, email, Slack, webhooks'},
  {id: 'privileged', label: 'Privileged', hint: 'Deploy, sudo, secrets, services'},
];

const DEFAULT_CLEARED: PermissionTier[] = ['read_only', 'local_safe'];

function formatTier(tier: PermissionTier): string {
  return tier.replaceAll('_', ' ');
}

function formatDecision(decision: GateDecisionKind): string {
  if (decision === 'auto_execute') return 'Auto-execute';
  if (decision === 'simulate_only') return 'Simulation only';
  return 'Needs approval';
}

function formatStatusLabel(status: ObjectiveRollup['status']): string {
  if (status === 'waiting_approval') return 'Waiting approval';
  return status.charAt(0).toUpperCase() + status.slice(1);
}

function formatUpdatedAt(ts: number): string {
  if (!ts || !Number.isFinite(ts)) return '';
  const ms = ts > 1e12 ? ts : ts * 1000;
  try {
    return new Date(ms).toLocaleTimeString([], {hour: '2-digit', minute: '2-digit', second: '2-digit'});
  } catch {
    return '';
  }
}

export function ObjectivesSection({gateway}: {gateway: PageProps['gateway']}) {
  const supported =
    typeof gateway.planObjective === 'function' &&
    typeof gateway.listObjectives === 'function' &&
    typeof gateway.getObjectiveRollup === 'function' &&
    typeof gateway.advanceObjectiveGate === 'function';

  const [title, setTitle] = useState('');
  const [objectiveText, setObjectiveText] = useState('');
  const [clearedTiers, setClearedTiers] = useState<PermissionTier[]>(DEFAULT_CLEARED);
  const [preview, setPreview] = useState<ObjectivePlanResult | null>(null);
  const [objectives, setObjectives] = useState<ObjectiveRollup[] | null>(null);
  const [selectedId, setSelectedId] = useState<string>('');
  const [selectedRollup, setSelectedRollup] = useState<ObjectiveRollup | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');

  const loadList = useCallback(async () => {
    if (!supported || typeof gateway.listObjectives !== 'function') return;
    try {
      const list = await gateway.listObjectives({limit: 30});
      setObjectives(list);
      setError('');
    } catch (err) {
      setObjectives([]);
      setError(err instanceof Error ? err.message : 'Could not load objective roll-ups.');
    }
  }, [gateway, supported]);

  const loadDetail = useCallback(
    async (objectiveId: string) => {
      if (!objectiveId || typeof gateway.getObjectiveRollup !== 'function') return;
      try {
        const rollup = await gateway.getObjectiveRollup(objectiveId);
        setSelectedRollup(rollup);
        setObjectives((prev) =>
          prev ? prev.map((r) => (r.objective_id === rollup.objective_id ? rollup : r)) : [rollup],
        );
      } catch (err) {
        setError(err instanceof Error ? err.message : 'Could not load objective detail.');
      }
    },
    [gateway],
  );

  useEffect(() => {
    if (!supported) return;
    void loadList();
  }, [supported, loadList]);

  useEffect(() => {
    if (!selectedId) {
      setSelectedRollup(null);
      return;
    }
    void loadDetail(selectedId);
  }, [selectedId, loadDetail]);

  if (!supported) return null;

  function toggleTier(tier: PermissionTier) {
    setClearedTiers((prev) =>
      prev.includes(tier) ? prev.filter((t) => t !== tier) : [...prev, tier],
    );
  }

  async function submitObjective(mode: 'plan' | 'agent') {
    if (busy || !objectiveText.trim() || typeof gateway.planObjective !== 'function') return;
    setBusy(true);
    setError('');
    setNotice('');
    try {
      const result = await gateway.planObjective({
        title: title.trim() || undefined,
        objective: objectiveText.trim(),
        mode,
        cleared_tiers: clearedTiers,
      });
      if (result.enqueued) {
        setPreview(null);
        setTitle('');
        setObjectiveText('');
        const n = result.plan.steps.length;
        setNotice(
          result.rollup?.summary ||
            'Enqueued objective ' + result.objective_id + ' (' + n + ' step' + (n === 1 ? '' : 's') + ').',
        );
        if (result.rollup) {
          setSelectedId(result.rollup.objective_id);
          setSelectedRollup(result.rollup);
        }
        await loadList();
      } else {
        setPreview(result);
        const n = result.plan.steps.length;
        setNotice(
          'Dry-run plan ready: ' + n + ' step' + (n === 1 ? '' : 's') + ' classified. No jobs enqueued yet.',
        );
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Objective planning failed.');
    } finally {
      setBusy(false);
    }
  }

  async function handleAdvance(objectiveId: string) {
    if (busy || typeof gateway.advanceObjectiveGate !== 'function') return;
    setBusy(true);
    setError('');
    setNotice('');
    try {
      const res = await gateway.advanceObjectiveGate(objectiveId, {cleared_tiers: clearedTiers});
      setSelectedRollup(res.rollup);
      setObjectives((prev) =>
        prev ? prev.map((r) => (r.objective_id === res.rollup.objective_id ? res.rollup : r)) : [res.rollup],
      );
      setNotice(
        res.mutated_count > 0
          ? 'Advanced gate on ' + res.mutated_count + ' step' + (res.mutated_count === 1 ? '' : 's') + '.'
          : 'Gate evaluated — no waiting steps changed state.',
      );
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not advance objective gate.');
    } finally {
      setBusy(false);
    }
  }

  async function handleApproveJob(itemId: string, objectiveId: string) {
    if (busy || typeof gateway.moveTaskBoardItem !== 'function') return;
    setBusy(true);
    setError('');
    setNotice('');
    try {
      await gateway.moveTaskBoardItem(itemId, 'answer', {text: 'Owner approved via Objectives UI'});
      setNotice('Approved step ' + itemId + '.');
      await loadDetail(objectiveId);
      await loadList();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not approve step.');
    } finally {
      setBusy(false);
    }
  }

  const decisionsByKey = new Map(
    (preview?.plan.decisions || []).map((d) => [d.step_key, d]),
  );

  return (
    <section className="objective-section" aria-label="Objective planner and status roll-ups">
      <div className="bot-team-panel-bar">
        <div>
          <h2>Objectives &amp; Permission-Tier Gate <small>{objectives ? objectives.length : ''}</small></h2>
          <p className="bot-team-meta">
            Split multi-step objectives into a DAG, auto-run cleared tiers, hold higher tiers for owner approval, and keep hardware steps simulation-only.
          </p>
        </div>
        <button type="button" disabled={busy} onClick={() => void loadList()}>
          Refresh
        </button>
      </div>

      {error && <p role="alert" className="objective-error">{error}</p>}
      {notice && <p role="status" className="objective-notice">{notice}</p>}

      <form
        className="objective-form"
        onSubmit={(e) => {
          e.preventDefault();
          void submitObjective('plan');
        }}
      >
        <input
          type="text"
          aria-label="Objective title"
          placeholder="Optional title (e.g. Nightly gateway health & test sweep)"
          value={title}
          disabled={busy}
          onChange={(e) => setTitle(e.target.value)}
        />
        <textarea
          rows={3}
          aria-label="Objective steps"
          placeholder="Describe an objective (one step per line or numbered steps, 1–15 steps)…"
          value={objectiveText}
          disabled={busy}
          onChange={(e) => setObjectiveText(e.target.value)}
        />
        <div className="objective-tiers" role="group" aria-label="Cleared auto-execution tiers">
          <span className="objective-tiers-label">Cleared tiers:</span>
          {SELECTABLE_TIERS.map((t) => (
            <label key={t.id} className="objective-tier-chip" title={t.hint}>
              <input
                type="checkbox"
                checked={clearedTiers.includes(t.id)}
                disabled={busy}
                onChange={() => toggleTier(t.id)}
              />
              <span>{t.label}</span>
            </label>
          ))}
          <span
            className="objective-tier-chip locked"
            title="Hardware/actuation steps are always routed to DryRunSimulator (physical drivers disabled)."
          >
            Actuation: Simulation only
          </span>
        </div>
        <div className="bot-team-form-actions">
          <button type="submit" disabled={busy || !objectiveText.trim()}>
            {busy ? 'Working…' : 'Preview plan'}
          </button>
          <button
            type="button"
            className="agent-open-chat"
            disabled={busy || !objectiveText.trim()}
            onClick={() => void submitObjective('agent')}
          >
            Enqueue &amp; run
          </button>
          {preview && (
            <button type="button" disabled={busy} onClick={() => setPreview(null)}>
              Clear preview
            </button>
          )}
        </div>
      </form>

      {preview && (
        <div className="objective-preview" aria-label="Objective plan preview">
          <div className="bot-team-detail-head">
            <strong>Plan preview: {preview.plan.title}</strong>
            <span className="bot-team-badge">
              {preview.plan.steps.length} step{preview.plan.steps.length === 1 ? '' : 's'} · risk: {preview.plan.dry_run.risk_level}
            </span>
          </div>
          {preview.plan.dry_run.summary && (
            <p className="bot-team-meta">{preview.plan.dry_run.summary}</p>
          )}
          <ol className="objective-step-list">
            {preview.plan.steps.map((step) => {
              const dec = decisionsByKey.get(step.key);
              return (
                <li key={step.key} className="objective-step-row">
                  <div className="objective-step-head">
                    <strong>{step.title}</strong>
                    <span className="bot-team-badge">{formatTier(step.tier)}</span>
                    {dec && (
                      <span className={'objective-decision decision-' + dec.decision}>
                        {formatDecision(dec.decision)}
                      </span>
                    )}
                    {step.needs.length > 0 && (
                      <span className="bot-team-meta">needs: {step.needs.join(', ')}</span>
                    )}
                  </div>
                  {dec?.reason && <div className="bot-team-meta">{dec.reason}</div>}
                </li>
              );
            })}
          </ol>
          <div className="bot-team-form-actions">
            <button
              type="button"
              className="agent-open-chat"
              disabled={busy}
              onClick={() => void submitObjective('agent')}
            >
              Enqueue this plan
            </button>
          </div>
        </div>
      )}

      <div className="objective-list">
        {objectives === null ? (
          <p role="status">Loading objectives…</p>
        ) : objectives.length === 0 ? (
          <p className="bot-team-meta">No objectives enqueued yet. Preview or enqueue one above to track a single status roll-up.</p>
        ) : (
          objectives.map((obj) => {
            const isSelected = selectedId === obj.objective_id;
            const detail = isSelected && selectedRollup?.objective_id === obj.objective_id ? selectedRollup : obj;
            const waitingTotal = detail.counts.waiting + detail.counts.ready;
            return (
              <div key={obj.objective_id} className={'objective-card' + (isSelected ? ' selected' : '')}>
                <button
                  type="button"
                  className="objective-card-head"
                  onClick={() => setSelectedId(isSelected ? '' : obj.objective_id)}
                >
                  <div className="objective-card-title">
                    <strong>{detail.title}</strong>
                    <span className={'objective-status status-' + detail.status}>
                      {formatStatusLabel(detail.status)}
                    </span>
                    {detail.counts.simulated > 0 && (
                      <span className="objective-decision decision-simulate_only">
                        {detail.counts.simulated} simulated
                      </span>
                    )}
                  </div>
                  <div className="objective-card-counts">
                    <span>{detail.counts.done}/{detail.counts.total} done</span>
                    <span>{detail.counts.working} working</span>
                    <span>{waitingTotal} waiting</span>
                    {detail.counts.needs_approval > 0 && (
                      <span className="objective-needs-approval">{detail.counts.needs_approval} needs approval</span>
                    )}
                    {detail.counts.failed > 0 && (
                      <span className="objective-failed">{detail.counts.failed} failed</span>
                    )}
                    {detail.updated_at > 0 && <span>{formatUpdatedAt(detail.updated_at)}</span>}
                  </div>
                  <div className="bot-team-meta">{detail.summary}</div>
                </button>

                {isSelected && (
                  <div className="objective-detail">
                    <div className="bot-team-panel-bar">
                      <span className="bot-team-meta">ID: {detail.objective_id}</span>
                      <div className="bot-team-form-actions">
                        <button
                          type="button"
                          disabled={busy}
                          onClick={() => void handleAdvance(detail.objective_id)}
                        >
                          Advance gate
                        </button>
                        <button
                          type="button"
                          disabled={busy}
                          onClick={() => void loadDetail(detail.objective_id)}
                        >
                          Reload roll-up
                        </button>
                      </div>
                    </div>

                    <div className="objective-job-list">
                      {detail.jobs.map((job) => (
                        <div key={job.item_id} className="objective-job-row">
                          <div className="objective-step-head">
                            <strong>{job.title}</strong>
                            <span className="bot-team-badge">{job.state}</span>
                            <span className="bot-team-badge">{formatTier(job.permission_tier)}</span>
                            <span className={'objective-decision decision-' + job.gate_decision}>
                              {job.simulation_only ? 'Simulation only' : formatDecision(job.gate_decision)}
                            </span>
                            {job.needs.length > 0 && (
                              <span className="bot-team-meta">needs: {job.needs.join(', ')}</span>
                            )}
                          </div>
                          {job.question && (
                            <div className="bot-team-callout">
                              {job.question}
                              {job.state === 'needs_person' && typeof gateway.moveTaskBoardItem === 'function' && (
                                <button
                                  type="button"
                                  disabled={busy}
                                  style={{marginLeft: 8}}
                                  onClick={() => void handleApproveJob(job.item_id, detail.objective_id)}
                                >
                                  Approve &amp; resume
                                </button>
                              )}
                            </div>
                          )}
                          {job.result && <div className="bot-team-meta">{job.result}</div>}
                        </div>
                      ))}
                    </div>
                  </div>
                )}
              </div>
            );
          })
        )}
      </div>
    </section>
  );
}
