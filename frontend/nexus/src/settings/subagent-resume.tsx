import { useCallback, useEffect, useState, type FormEvent } from 'react';
import type {
  SubagentAutoResumeResult,
  SubagentContinueResult,
  SubagentResumeDetailResult,
  SubagentResumeItem,
  SubagentResumeListResult,
  SubagentValidateResult,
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
  const [list, setList] = useState<SubagentResumeListResult | null>(null);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState('');
  const [error, setError] = useState('');

  const [statusFilter, setStatusFilter] = useState('');
  const [resumableOnly, setResumableOnly] = useState(false);
  const [withSchemaOnly, setWithSchemaOnly] = useState(false);
  const [withWorktreeOnly, setWithWorktreeOnly] = useState(false);
  const [limitFilter, setLimitFilter] = useState('50');

  const [autoResumeDispatch, setAutoResumeDispatch] = useState(false);
  const [lastAutoResume, setLastAutoResume] = useState<SubagentAutoResumeResult | null>(null);

  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [selectedItem, setSelectedItem] = useState<SubagentResumeItem | null>(null);
  const [selectedDetail, setSelectedDetail] = useState<SubagentResumeDetailResult | null>(null);
  const [detailLoading, setDetailLoading] = useState(false);

  const [continueInstruction, setContinueInstruction] = useState('');
  const [continueResetRetries, setContinueResetRetries] = useState(false);
  const [continueDispatch, setContinueDispatch] = useState(true);
  const [lastContinue, setLastContinue] = useState<SubagentContinueResult | null>(null);

  const [stopReason, setStopReason] = useState('paused');
  const [stopKeepsWorktree, setStopKeepsWorktree] = useState(true);
  const [stopPause, setStopPause] = useState(true);

  const [checkpointStep, setCheckpointStep] = useState('1');
  const [checkpointSummary, setCheckpointSummary] = useState('');
  const [checkpointArtifacts, setCheckpointArtifacts] = useState('');

  const [specSchemaJson, setSpecSchemaJson] = useState('');
  const [specMaxSchemaRetries, setSpecMaxSchemaRetries] = useState('2');
  const [specKeepsWorktree, setSpecKeepsWorktree] = useState(false);
  const [specWorktreePath, setSpecWorktreePath] = useState('');
  const [specWorktreeLeaseId, setSpecWorktreeLeaseId] = useState('');
  const [specAutoResume, setSpecAutoResume] = useState(true);
  const [specMaxAutoResumes, setSpecMaxAutoResumes] = useState('1');

  const [validateText, setValidateText] = useState('');
  const [validateVerdict, setValidateVerdict] = useState('complete');
  const [lastValidate, setLastValidate] = useState<SubagentValidateResult | null>(null);

  const available = Boolean(
    gateway.listSubagentResumes
      && gateway.getSubagentResume
      && gateway.setSubagentResumeSpec
      && gateway.checkpointSubagent
      && gateway.stopSubagentResume
      && gateway.continueSubagent
      && gateway.validateSubagentOutput
      && gateway.runSubagentAutoResume,
  );

  const syncFormFromItem = useCallback((item: SubagentResumeItem) => {
    const spec = item.resume_spec;
    setCheckpointStep(String(Math.max(1, spec.checkpoint_step + 1)));
    setCheckpointSummary('');
    setCheckpointArtifacts('');
    setStopReason(spec.last_stop_reason || 'paused');
    setStopKeepsWorktree(spec.keeps_worktree);
    setStopPause(true);
    setSpecSchemaJson(spec.output_schema ? JSON.stringify(spec.output_schema, null, 2) : '');
    setSpecMaxSchemaRetries(String(spec.max_schema_retries));
    setSpecKeepsWorktree(spec.keeps_worktree);
    setSpecWorktreePath(spec.worktree_path);
    setSpecWorktreeLeaseId(spec.worktree_lease_id);
    setSpecAutoResume(spec.auto_resume_enabled);
    setSpecMaxAutoResumes(String(spec.max_auto_resumes));
  }, []);

  const refresh = useCallback(async () => {
    if (!gateway.listSubagentResumes) {
      setLoading(false);
      return;
    }
    setLoading(true);
    setError('');
    try {
      const parsedLimit = Math.max(1, Math.min(200, Number(limitFilter) || 50));
      const data = await gateway.listSubagentResumes({
        status: statusFilter || undefined,
        resumable_only: resumableOnly || undefined,
        with_schema: withSchemaOnly || undefined,
        with_worktree: withWorktreeOnly || undefined,
        limit: parsedLimit,
      });
      setList(data);
      if (selectedId) {
        const updated = data.items.find((it) => it.assignment.assignment_id === selectedId) ?? null;
        if (updated) setSelectedItem(updated);
      }
    } catch (err) {
      setError(errorMessage(err, 'Failed to load resumable subagents.'));
    } finally {
      setLoading(false);
    }
  }, [gateway, statusFilter, resumableOnly, withSchemaOnly, withWorktreeOnly, limitFilter, selectedId]);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  function onInspect(item: SubagentResumeItem) {
    const id = item.assignment.assignment_id;
    if (selectedId === id) {
      setSelectedId(null);
      setSelectedItem(null);
      setSelectedDetail(null);
      setLastContinue(null);
      setLastValidate(null);
      return;
    }
    setSelectedId(id);
    setSelectedItem(item);
    setSelectedDetail(null);
    setLastContinue(null);
    setLastValidate(null);
    setContinueInstruction('');
    setContinueResetRetries(false);
    setContinueDispatch(true);
    setValidateText('');
    setValidateVerdict('complete');
    syncFormFromItem(item);
  }

  async function onLoadDetail(assignmentId: string) {
    if (!gateway.getSubagentResume) return;
    setDetailLoading(true);
    setError('');
    try {
      const detail = await gateway.getSubagentResume(assignmentId, {
        include_brief: true,
        include_events: true,
      });
      setSelectedDetail(detail);
      setSelectedItem({
        assignment: detail.assignment,
        resume_spec: detail.resume_spec,
        continuable: detail.continuable,
      });
    } catch (err) {
      setError(errorMessage(err, 'Failed to load assignment brief and events.'));
    } finally {
      setDetailLoading(false);
    }
  }

  async function onRunAutoResume(e: FormEvent) {
    e.preventDefault();
    if (!gateway.runSubagentAutoResume) return;
    setBusy(true);
    setError('');
    setNotice('');
    try {
      const report = await gateway.runSubagentAutoResume(autoResumeDispatch);
      setLastAutoResume(report);
      setNotice(
        'Auto-resume reconciliation completed: '
          + report.resumed.length + ' resumed, '
          + report.deferred_manual.length + ' deferred to manual, '
          + report.skipped_outward.length + ' skipped (outward).',
      );
      await refresh();
    } catch (err) {
      setError(errorMessage(err, 'Failed to run post-restart auto-resume.'));
    } finally {
      setBusy(false);
    }
  }

  async function onContinueSubmit(e: FormEvent) {
    e.preventDefault();
    if (!selectedItem || !gateway.continueSubagent) return;
    setBusy(true);
    setError('');
    setNotice('');
    try {
      const res = await gateway.continueSubagent(selectedItem.assignment.assignment_id, {
        instruction: continueInstruction.trim(),
        reset_schema_retries: continueResetRetries,
        dispatch: continueDispatch,
      });
      setLastContinue(res);
      if (res.ok) {
        setNotice(
          'Continued ' + res.assignment_id + ' (status: ' + res.status
            + (res.dispatched === true ? ', dispatched' : res.dispatched === false ? ', dispatch failed' : '')
            + ').',
        );
        setContinueInstruction('');
        await refresh();
      } else {
        setError(res.error || 'Assignment cannot be continued in status ' + res.status + '.');
      }
    } catch (err) {
      setError(errorMessage(err, 'Failed to continue subagent.'));
    } finally {
      setBusy(false);
    }
  }

  async function onStopSubmit(e: FormEvent) {
    e.preventDefault();
    if (!selectedItem || !gateway.stopSubagentResume) return;
    setBusy(true);
    setError('');
    setNotice('');
    try {
      const res = await gateway.stopSubagentResume(selectedItem.assignment.assignment_id, {
        reason: stopReason.trim() || 'paused',
        keeps_worktree: stopKeepsWorktree,
        pause: stopPause,
      });
      setNotice(
        'Recorded stop for ' + res.assignment_id + ' (status: ' + res.status
          + ', keeps_worktree: ' + String(res.keeps_worktree) + ').',
      );
      await refresh();
    } catch (err) {
      setError(errorMessage(err, 'Failed to record subagent stop.'));
    } finally {
      setBusy(false);
    }
  }

  async function onCheckpointSubmit(e: FormEvent) {
    e.preventDefault();
    if (!selectedItem || !gateway.checkpointSubagent) return;
    const stepNum = Math.max(0, Math.floor(Number(checkpointStep) || 0));
    const artifacts = checkpointArtifacts
      .split(',')
      .map((s) => s.trim())
      .filter(Boolean);
    setBusy(true);
    setError('');
    setNotice('');
    try {
      const res = await gateway.checkpointSubagent(selectedItem.assignment.assignment_id, {
        step: stepNum,
        summary: checkpointSummary.trim(),
        artifacts,
      });
      setNotice('Saved checkpoint step ' + res.resume_spec.checkpoint_step + ' for ' + res.assignment_id + '.');
      setCheckpointStep(String(res.resume_spec.checkpoint_step + 1));
      setCheckpointSummary('');
      setCheckpointArtifacts('');
      await refresh();
    } catch (err) {
      setError(errorMessage(err, 'Failed to save subagent checkpoint.'));
    } finally {
      setBusy(false);
    }
  }

  async function onSpecSubmit(e: FormEvent) {
    e.preventDefault();
    if (!selectedItem || !gateway.setSubagentResumeSpec) return;
    let parsedSchema: Record<string, unknown> | null = null;
    if (specSchemaJson.trim()) {
      try {
        const raw = JSON.parse(specSchemaJson);
        if (!raw || typeof raw !== 'object' || Array.isArray(raw)) {
          setError('Output schema must be a JSON object (or leave blank to clear).');
          return;
        }
        parsedSchema = raw as Record<string, unknown>;
      } catch {
        setError('Output schema is not valid JSON.');
        return;
      }
    }
    setBusy(true);
    setError('');
    setNotice('');
    try {
      const res = await gateway.setSubagentResumeSpec(selectedItem.assignment.assignment_id, {
        output_schema: parsedSchema,
        max_schema_retries: Math.max(0, Math.floor(Number(specMaxSchemaRetries) || 0)),
        keeps_worktree: specKeepsWorktree,
        worktree_path: specWorktreePath.trim(),
        worktree_lease_id: specWorktreeLeaseId.trim(),
        auto_resume_enabled: specAutoResume,
        max_auto_resumes: Math.max(0, Math.floor(Number(specMaxAutoResumes) || 0)),
      });
      setNotice('Updated resume spec for ' + res.assignment_id + '.');
      await refresh();
    } catch (err) {
      setError(errorMessage(err, 'Failed to update subagent resume spec.'));
    } finally {
      setBusy(false);
    }
  }

  async function onValidateSubmit(e: FormEvent) {
    e.preventDefault();
    if (!selectedItem || !gateway.validateSubagentOutput) return;
    setBusy(true);
    setError('');
    setNotice('');
    try {
      const res = await gateway.validateSubagentOutput(selectedItem.assignment.assignment_id, {
        result_text: validateText,
        verdict: validateVerdict,
      });
      setLastValidate(res);
      if (res.valid) {
        setNotice('Output contract passed; assignment settled as ' + res.status + '.');
      } else if (res.retrying) {
        setNotice(
          'Output contract failed; scheduled retry ' + (res.attempt ?? 1) + '/' + (res.max_retries ?? 0) + '.',
        );
      } else {
        setError('Output contract failed and retries are exhausted (' + res.errors.join('; ') + ').');
      }
      await refresh();
    } catch (err) {
      setError(errorMessage(err, 'Failed to validate subagent output.'));
    } finally {
      setBusy(false);
    }
  }

  if (!available) {
    return (
      <section>
        <h2>Resumable subagents</h2>
        <div className="ns-card">
          <div className="ns-line">
            <div>
              <strong>Unavailable on this Gateway</strong>
              <p>Connect to a local Jaeger Gateway supporting /v1/system/subagents/resume.</p>
            </div>
          </div>
        </div>
      </section>
    );
  }

  const counts = list?.counts;
  const items = list?.items ?? [];

  return (
    <>
      <section>
        <h2>Resumable subagents</h2>
        <p>
          Owner-local inspection and lifecycle controls for durable subagent resume, checkpoints,
          JSON Schema output contracts, worktree retention, manual continuation, and post-restart auto-resume.
        </p>
        {error && <div className="ns-card"><div className="ns-line" role="alert">{error}</div></div>}
        {notice && <div className="ns-card"><div className="ns-line" role="status">{notice}</div></div>}

        <div className="ns-card">
          <div className="ns-line">
            <div>
              <strong>
                Assignments: {list ? list.total + ' total' : loading ? 'Loading…' : '0 total'}
              </strong>
              <p>
                Continuable: {counts?.resumable ?? 0} · With schema: {counts?.with_schema ?? 0} ·
                Worktree retained: {counts?.with_worktree ?? 0} · Auto-resume enabled: {counts?.auto_resume_enabled ?? 0}
              </p>
            </div>
            <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
              <button type="button" disabled={loading || busy} onClick={() => void refresh()}>
                Refresh
              </button>
            </div>
          </div>

          <form className="ns-line" onSubmit={(e) => void onRunAutoResume(e)} style={{ flexWrap: 'wrap', gap: 8 }}>
            <div style={{ flex: 1, minWidth: 200 }}>
              <strong>Post-restart auto-resume</strong>
              <p>Reconcile interrupted runs and auto-resume eligible assignments within their max_auto_resumes budget.</p>
            </div>
            <div style={{ display: 'flex', gap: 10, flexWrap: 'wrap', alignItems: 'center' }}>
              <label style={{ display: 'flex', gap: 6, alignItems: 'center' }}>
                <input
                  type="checkbox"
                  checked={autoResumeDispatch}
                  disabled={busy}
                  onChange={(e) => setAutoResumeDispatch(e.target.checked)}
                />
                Dispatch workers
              </label>
              <button type="submit" disabled={busy}>
                {busy ? 'Working…' : 'Run auto-resume'}
              </button>
            </div>
          </form>

          {lastAutoResume && (
            <div className="ns-line">
              <div>
                <strong>Last auto-resume report</strong>
                <p>
                  Resumed: {lastAutoResume.resumed.length > 0 ? lastAutoResume.resumed.join(', ') : 'none'} ·
                  Deferred manual: {lastAutoResume.deferred_manual.length > 0 ? lastAutoResume.deferred_manual.join(', ') : 'none'} ·
                  Skipped outward: {lastAutoResume.skipped_outward.length > 0 ? lastAutoResume.skipped_outward.join(', ') : 'none'}
                </p>
                {lastAutoResume.dispatch_errors.length > 0 && (
                  <p>
                    Dispatch errors: {lastAutoResume.dispatch_errors.map((d) => d.assignment_id + ': ' + d.error).join('; ')}
                  </p>
                )}
              </div>
            </div>
          )}
        </div>
      </section>

      <section>
        <h2>Assignments</h2>
        <div className="ns-card">
          <form
            className="ns-line"
            onSubmit={(e) => {
              e.preventDefault();
              void refresh();
            }}
            style={{ flexWrap: 'wrap', gap: 8 }}
          >
            <select
              aria-label="Filter by status"
              value={statusFilter}
              onChange={(e) => setStatusFilter(e.target.value)}
            >
              <option value="">All statuses</option>
              <option value="queued">queued</option>
              <option value="running">running</option>
              <option value="paused">paused</option>
              <option value="needs_input">needs_input</option>
              <option value="completed">completed</option>
              <option value="failed">failed</option>
            </select>
            <label style={{ display: 'flex', gap: 6, alignItems: 'center' }}>
              <input
                type="checkbox"
                checked={resumableOnly}
                onChange={(e) => setResumableOnly(e.target.checked)}
              />
              Continuable only
            </label>
            <label style={{ display: 'flex', gap: 6, alignItems: 'center' }}>
              <input
                type="checkbox"
                checked={withSchemaOnly}
                onChange={(e) => setWithSchemaOnly(e.target.checked)}
              />
              With schema
            </label>
            <label style={{ display: 'flex', gap: 6, alignItems: 'center' }}>
              <input
                type="checkbox"
                checked={withWorktreeOnly}
                onChange={(e) => setWithWorktreeOnly(e.target.checked)}
              />
              With worktree
            </label>
            <input
              type="number"
              aria-label="Limit"
              min={1}
              max={200}
              value={limitFilter}
              onChange={(e) => setLimitFilter(e.target.value)}
              style={{ width: 76 }}
            />
            <button type="submit" disabled={loading || busy}>
              Apply
            </button>
          </form>

          {items.length === 0 ? (
            <div className="ns-line">
              <div>
                <strong>{loading ? 'Loading assignments…' : 'No matching assignments'}</strong>
                <p>No subagent assignments match the current filter.</p>
              </div>
            </div>
          ) : (
            items.map((item) => {
              const a = item.assignment;
              const spec = item.resume_spec;
              const active = selectedId === a.assignment_id;
              return (
                <div className="ns-line" key={a.assignment_id}>
                  <div style={{ flex: 1, minWidth: 220 }}>
                    <strong>
                      {a.title || a.assignment_id} ({a.status})
                    </strong>
                    <p>
                      ID: {a.assignment_id} · Assignee: {a.assignee || '—'} ·
                      Executions: {a.executions} · Continuations: {a.continuations} · Restarts: {a.restarts}
                    </p>
                    <p>
                      Checkpoint: step {spec.checkpoint_step}
                      {spec.checkpoint_summary ? ' (' + spec.checkpoint_summary + ')' : ''} ·
                      Schema: {spec.output_schema ? 'yes (' + spec.schema_retries + '/' + spec.max_schema_retries + ' retries)' : 'none'} ·
                      Worktree: {spec.keeps_worktree ? (spec.worktree_lease_id || spec.worktree_path || 'retained') : 'no'} ·
                      Updated: {formatEpoch(a.updated_at)}
                    </p>
                  </div>
                  <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
                    <button type="button" disabled={busy} onClick={() => onInspect(item)}>
                      {active ? 'Close' : 'Inspect'}
                    </button>
                  </div>
                </div>
              );
            })
          )}
        </div>
      </section>

      {selectedItem && (
        <section>
          <h2>Assignment: {selectedItem.assignment.assignment_id}</h2>
          <div className="ns-card">
            <div className="ns-line">
              <div>
                <strong>
                  {selectedItem.assignment.title || selectedItem.assignment.assignment_id} · {selectedItem.assignment.status}
                </strong>
                <p>
                  Continuable: {selectedItem.continuable ? 'yes' : 'no'} ·
                  Outcome: {selectedItem.assignment.outcome || '—'}
                  {selectedItem.assignment.outcome_detail ? ' — ' + selectedItem.assignment.outcome_detail : ''}
                </p>
                {selectedItem.resume_spec.last_stop_reason && (
                  <p>Last stop reason: {selectedItem.resume_spec.last_stop_reason}</p>
                )}
                {selectedItem.resume_spec.checkpoint_artifacts.length > 0 && (
                  <p>Checkpoint artifacts: {selectedItem.resume_spec.checkpoint_artifacts.join(', ')}</p>
                )}
                {selectedItem.resume_spec.last_validation_errors.length > 0 && (
                  <p>Last validation errors: {selectedItem.resume_spec.last_validation_errors.join('; ')}</p>
                )}
              </div>
              <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
                <button
                  type="button"
                  disabled={detailLoading || busy}
                  onClick={() => void onLoadDetail(selectedItem.assignment.assignment_id)}
                >
                  {detailLoading ? 'Loading…' : 'Load brief & events'}
                </button>
              </div>
            </div>

            {selectedItem.resume_spec.parsed_output !== null && selectedItem.resume_spec.parsed_output !== undefined && (
              <div className="ns-line" style={{ flexDirection: 'column', alignItems: 'stretch' }}>
                <strong>Validated parsed output</strong>
                <pre style={{ margin: '6px 0 0', overflowX: 'auto', fontSize: 12 }}>
                  {JSON.stringify(selectedItem.resume_spec.parsed_output, null, 2)}
                </pre>
              </div>
            )}

            {selectedItem.resume_spec.continuation_history.length > 0 && (
              <div className="ns-line" style={{ flexDirection: 'column', alignItems: 'stretch' }}>
                <strong>Continuation history ({selectedItem.resume_spec.continuation_history.length})</strong>
                {selectedItem.resume_spec.continuation_history.map((entry, idx) => (
                  <p key={idx} style={{ margin: '4px 0 0' }}>
                    [{formatEpoch(entry.at)}] {entry.requester || 'owner'} ({entry.from_status || '—'}): {entry.instruction || '(no instruction)'}
                  </p>
                ))}
              </div>
            )}

            {selectedDetail?.brief && (
              <div className="ns-line" style={{ flexDirection: 'column', alignItems: 'stretch' }}>
                <strong>Effective runnable brief</strong>
                <pre style={{ margin: '6px 0 0', overflowX: 'auto', whiteSpace: 'pre-wrap', fontSize: 12 }}>
                  {selectedDetail.brief}
                </pre>
              </div>
            )}

            {selectedDetail?.events && selectedDetail.events.length > 0 && (
              <div className="ns-line" style={{ flexDirection: 'column', alignItems: 'stretch' }}>
                <strong>Recent events ({selectedDetail.events.length})</strong>
                {selectedDetail.events.map((ev, idx) => (
                  <p key={ev.id ?? idx} style={{ margin: '4px 0 0' }}>
                    [{formatEpoch(ev.created_at)}] {ev.event_type}: {ev.detail || '—'}
                  </p>
                ))}
              </div>
            )}

            <form className="ns-line" onSubmit={(e) => void onContinueSubmit(e)} style={{ flexDirection: 'column', alignItems: 'stretch', gap: 8 }}>
              <strong>Continue subagent (durable resume)</strong>
              <input
                type="text"
                aria-label="Continue instruction"
                placeholder="Follow-up instruction for resumed run (optional)"
                value={continueInstruction}
                disabled={busy}
                onChange={(e) => setContinueInstruction(e.target.value)}
              />
              <div style={{ display: 'flex', gap: 12, flexWrap: 'wrap', alignItems: 'center' }}>
                <label style={{ display: 'flex', gap: 6, alignItems: 'center' }}>
                  <input
                    type="checkbox"
                    checked={continueResetRetries}
                    disabled={busy}
                    onChange={(e) => setContinueResetRetries(e.target.checked)}
                  />
                  Reset schema retries
                </label>
                <label style={{ display: 'flex', gap: 6, alignItems: 'center' }}>
                  <input
                    type="checkbox"
                    checked={continueDispatch}
                    disabled={busy}
                    onChange={(e) => setContinueDispatch(e.target.checked)}
                  />
                  Dispatch worker
                </label>
                <button type="submit" disabled={busy}>
                  Continue
                </button>
              </div>
              {lastContinue && (
                <p>
                  Result: {lastContinue.ok ? 'queued' : 'rejected'} (status: {lastContinue.status}
                  {lastContinue.error ? ' — ' + lastContinue.error : ''})
                </p>
              )}
            </form>

            <form className="ns-line" onSubmit={(e) => void onStopSubmit(e)} style={{ flexDirection: 'column', alignItems: 'stretch', gap: 8 }}>
              <strong>Record resumable stop / pause</strong>
              <div style={{ display: 'flex', gap: 10, flexWrap: 'wrap', alignItems: 'center' }}>
                <input
                  type="text"
                  aria-label="Stop reason"
                  placeholder="Reason (e.g. paused)"
                  value={stopReason}
                  disabled={busy}
                  onChange={(e) => setStopReason(e.target.value)}
                  style={{ flex: 1, minWidth: 180 }}
                />
                <label style={{ display: 'flex', gap: 6, alignItems: 'center' }}>
                  <input
                    type="checkbox"
                    checked={stopKeepsWorktree}
                    disabled={busy}
                    onChange={(e) => setStopKeepsWorktree(e.target.checked)}
                  />
                  Keep worktree
                </label>
                <label style={{ display: 'flex', gap: 6, alignItems: 'center' }}>
                  <input
                    type="checkbox"
                    checked={stopPause}
                    disabled={busy}
                    onChange={(e) => setStopPause(e.target.checked)}
                  />
                  Pause assignment
                </label>
                <button type="submit" disabled={busy}>
                  Record stop
                </button>
              </div>
            </form>

            <form className="ns-line" onSubmit={(e) => void onCheckpointSubmit(e)} style={{ flexDirection: 'column', alignItems: 'stretch', gap: 8 }}>
              <strong>Save progress checkpoint</strong>
              <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', alignItems: 'center' }}>
                <input
                  type="number"
                  aria-label="Checkpoint step"
                  min={0}
                  value={checkpointStep}
                  disabled={busy}
                  onChange={(e) => setCheckpointStep(e.target.value)}
                  style={{ width: 84 }}
                />
                <input
                  type="text"
                  aria-label="Checkpoint summary"
                  placeholder="Progress summary"
                  value={checkpointSummary}
                  disabled={busy}
                  onChange={(e) => setCheckpointSummary(e.target.value)}
                  style={{ flex: 1, minWidth: 180 }}
                />
                <input
                  type="text"
                  aria-label="Checkpoint artifacts"
                  placeholder="Artifacts (comma-separated paths)"
                  value={checkpointArtifacts}
                  disabled={busy}
                  onChange={(e) => setCheckpointArtifacts(e.target.value)}
                  style={{ flex: 1, minWidth: 180 }}
                />
                <button type="submit" disabled={busy}>
                  Save checkpoint
                </button>
              </div>
            </form>

            <form className="ns-line" onSubmit={(e) => void onSpecSubmit(e)} style={{ flexDirection: 'column', alignItems: 'stretch', gap: 8 }}>
              <strong>Resume spec &amp; output-schema contract</strong>
              <textarea
                aria-label="Output JSON Schema"
                rows={4}
                placeholder='{"type":"object","required":["summary"],"properties":{"summary":{"type":"string"}}}'
                value={specSchemaJson}
                disabled={busy}
                onChange={(e) => setSpecSchemaJson(e.target.value)}
                style={{ fontFamily: 'monospace', fontSize: 12 }}
              />
              <div style={{ display: 'flex', gap: 10, flexWrap: 'wrap', alignItems: 'center' }}>
                <label style={{ display: 'flex', gap: 6, alignItems: 'center' }}>
                  Max schema retries
                  <input
                    type="number"
                    min={0}
                    value={specMaxSchemaRetries}
                    disabled={busy}
                    onChange={(e) => setSpecMaxSchemaRetries(e.target.value)}
                    style={{ width: 68 }}
                  />
                </label>
                <label style={{ display: 'flex', gap: 6, alignItems: 'center' }}>
                  <input
                    type="checkbox"
                    checked={specAutoResume}
                    disabled={busy}
                    onChange={(e) => setSpecAutoResume(e.target.checked)}
                  />
                  Auto-resume on restart
                </label>
                <label style={{ display: 'flex', gap: 6, alignItems: 'center' }}>
                  Max auto-resumes
                  <input
                    type="number"
                    min={0}
                    value={specMaxAutoResumes}
                    disabled={busy}
                    onChange={(e) => setSpecMaxAutoResumes(e.target.value)}
                    style={{ width: 68 }}
                  />
                </label>
              </div>
              <div style={{ display: 'flex', gap: 10, flexWrap: 'wrap', alignItems: 'center' }}>
                <label style={{ display: 'flex', gap: 6, alignItems: 'center' }}>
                  <input
                    type="checkbox"
                    checked={specKeepsWorktree}
                    disabled={busy}
                    onChange={(e) => setSpecKeepsWorktree(e.target.checked)}
                  />
                  Keep worktree
                </label>
                <input
                  type="text"
                  aria-label="Worktree path"
                  placeholder="Worktree path (optional)"
                  value={specWorktreePath}
                  disabled={busy}
                  onChange={(e) => setSpecWorktreePath(e.target.value)}
                  style={{ flex: 1, minWidth: 160 }}
                />
                <input
                  type="text"
                  aria-label="Worktree lease ID"
                  placeholder="Worktree lease ID (optional)"
                  value={specWorktreeLeaseId}
                  disabled={busy}
                  onChange={(e) => setSpecWorktreeLeaseId(e.target.value)}
                  style={{ width: 160 }}
                />
                <button type="submit" disabled={busy}>
                  Save spec
                </button>
              </div>
            </form>

            <form className="ns-line" onSubmit={(e) => void onValidateSubmit(e)} style={{ flexDirection: 'column', alignItems: 'stretch', gap: 8 }}>
              <strong>Validate &amp; settle output</strong>
              <textarea
                aria-label="Result text to validate"
                rows={3}
                placeholder='{"summary":"done"}'
                value={validateText}
                disabled={busy}
                onChange={(e) => setValidateText(e.target.value)}
                style={{ fontFamily: 'monospace', fontSize: 12 }}
              />
              <div style={{ display: 'flex', gap: 10, flexWrap: 'wrap', alignItems: 'center' }}>
                <select
                  aria-label="Settlement verdict"
                  value={validateVerdict}
                  disabled={busy}
                  onChange={(e) => setValidateVerdict(e.target.value)}
                >
                  <option value="complete">complete</option>
                  <option value="failed">failed</option>
                  <option value="needs_input">needs_input</option>
                </select>
                <button type="submit" disabled={busy}>
                  Validate &amp; settle
                </button>
              </div>
              {lastValidate && (
                <p>
                  Valid: {String(lastValidate.valid)} · Retrying: {String(lastValidate.retrying)} · Status: {lastValidate.status}
                  {lastValidate.errors.length > 0 ? ' · Errors: ' + lastValidate.errors.join('; ') : ''}
                </p>
              )}
            </form>
          </div>
        </section>
      )}
    </>
  );
}
