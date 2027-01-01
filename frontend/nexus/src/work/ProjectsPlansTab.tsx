import { useEffect, useState } from 'react';
import { CheckCircle2, Pause, Play, Plus, RefreshCw, ShieldCheck, Trash2, XCircle } from 'lucide-react';
import {
  actOnProjectPlan,
  computePlanProgress,
  createProject,
  createProjectPlan,
  getProjectPlans,
  listProjects,
  resumeProject,
  verifyProjectStep,
  visiblePlanActions,
  type ProjectPlanAction,
  type ProjectPlanRecord,
  type ProjectPlansResponse,
  type ProjectPlanStep,
  type ProjectRecord,
} from '../gateway/projectsPlans.ts';
import { ActiveGoalsPanel } from './ActiveGoalsPanel.tsx';
import './work-tabs.css';

function stepDeliverableStatus(step: ProjectPlanStep): { label: string; kind: 'ok' | 'fail' | 'pending' } | null {
  const check = step.verification?.ok !== undefined ? step.verification : step.live_deliverable_check;
  if (check && check.ok === true) return { label: 'Verified', kind: 'ok' };
  if (check && check.ok === false) return { label: check.error ? 'Check failed' : 'Unverified', kind: 'fail' };
  if (Array.isArray(step.deliverables) && step.deliverables.length > 0) {
    return { label: step.deliverables.length + ' deliverable' + (step.deliverables.length === 1 ? '' : 's'), kind: 'pending' };
  }
  return null;
}

export function ProjectsPlansTab({ projectsOnly, projectId, onOpenProject }: {
  projectsOnly?: boolean;
  projectId?: string;
  onOpenProject: (id: string, label: string) => void;
}) {
  const [projects, setProjects] = useState<ProjectRecord[]>([]);
  const selectedId = projectId ?? '';
  const [plansData, setPlansData] = useState<ProjectPlansResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const [showNewProj, setShowNewProj] = useState(false);
  const [projName, setProjName] = useState('');
  const [projPath, setProjPath] = useState('');

  const [showNewPlan, setShowNewPlan] = useState(false);
  const [planTitle, setPlanTitle] = useState('');
  const [planObjective, setPlanObjective] = useState('');
  const [planStepsText, setPlanStepsText] = useState('');
  const [planOwner, setPlanOwner] = useState('');

  const [verifyingStepId, setVerifyingStepId] = useState<string | null>(null);
  const [verifySummary, setVerifySummary] = useState('');

  async function refreshProjects() {
    setLoading(true);
    setError(null);
    try {
      const list = await listProjects();
      setProjects(list);
      const target = list.find(p => p.id === selectedId)?.id;
      if (target) {
        const res = await getProjectPlans(target);
        setPlansData(res);
      } else {
        setPlansData(null);
      }
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : 'Unable to load projects');
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    void refreshProjects();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  async function selectProject(id: string) {
    setError(null);
    setNotice(null);
    setLoading(true);
    try {
      const res = await getProjectPlans(id);
      setPlansData(res);
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : 'Unable to load project plans');
    } finally {
      setLoading(false);
    }
  }

  async function handleCreateProject(e: React.FormEvent) {
    e.preventDefault();
    if (!projName.trim()) return;
    setBusy(true);
    setError(null);
    try {
      const created = await createProject({
        name: projName.trim(),
        root_path: projPath.trim() || undefined,
      });
      setProjName('');
      setProjPath('');
      setShowNewProj(false);
      setNotice('Created project ' + created.name);
      onOpenProject(created.id, created.name);
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : 'Failed to create project');
    } finally {
      setBusy(false);
    }
  }

  async function handleCreatePlan(e: React.FormEvent) {
    e.preventDefault();
    if (!selectedId) return;
    const steps = planStepsText
      .split('\n')
      .map((s) => s.trim())
      .filter(Boolean)
      .map((title) => ({ title }));
    if (!planObjective.trim() && steps.length === 0) {
      setError('Provide an objective or at least one step.');
      return;
    }
    setBusy(true);
    setError(null);
    try {
      await createProjectPlan(selectedId, {
        title: planTitle.trim() || undefined,
        objective: steps.length === 0 ? planObjective.trim() : undefined,
        steps: steps.length > 0 ? steps : undefined,
        owner: planOwner.trim() || undefined,
      });
      setPlanTitle('');
      setPlanObjective('');
      setPlanStepsText('');
      setPlanOwner('');
      setShowNewPlan(false);
      setNotice('Multi-step plan created.');
      await selectProject(selectedId);
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : 'Failed to create plan');
    } finally {
      setBusy(false);
    }
  }

  async function handlePlanAction(planId: string, action: ProjectPlanAction) {
    if (!selectedId) return;
    setBusy(true);
    setError(null);
    try {
      await actOnProjectPlan(selectedId, planId, action);
      setNotice('Plan ' + action + ' succeeded.');
      await selectProject(selectedId);
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : 'Plan action failed');
    } finally {
      setBusy(false);
    }
  }

  async function handleVerifyStep(stepId: string) {
    if (!selectedId || !stepId) return;
    setBusy(true);
    setError(null);
    try {
      await verifyProjectStep(selectedId, stepId, verifySummary.trim() || 'Verified deliverables');
      setVerifyingStepId(null);
      setVerifySummary('');
      setNotice('Step deliverables verified.');
      await selectProject(selectedId);
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : 'Step verification failed');
    } finally {
      setBusy(false);
    }
  }

  async function handleResumeProject() {
    if (!selectedId) return;
    setBusy(true);
    setError(null);
    try {
      await resumeProject(selectedId);
      setNotice('Project continuation resumed.');
      await selectProject(selectedId);
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : 'Failed to resume project');
    } finally {
      setBusy(false);
    }
  }

  const plans: ProjectPlanRecord[] = Array.isArray(plansData?.summary?.plans)
    ? plansData.summary.plans
    : [];
  const selectedProject = projects.find((p) => p.id === selectedId) || null;

  return (
    <div className="jg-plans-wrap">
      {!projectId && <aside className="jg-plans-rail" aria-label="Projects">
        <div className="jg-plans-head">
          <h2>Projects ({projects.length})</h2>
          <button
            type="button"
            className="jg-plans-btn"
            onClick={() => setShowNewProj((v) => !v)}
            disabled={busy}
          >
            <Plus size={13} /> New
          </button>
        </div>
        {showNewProj ? (
          <form className="jg-plans-form" onSubmit={(e) => void handleCreateProject(e)}>
            <input
              type="text"
              placeholder="Project name"
              value={projName}
              onChange={(e) => setProjName(e.target.value)}
              required
            />
            <input
              type="text"
              placeholder="Root path (optional)"
              value={projPath}
              onChange={(e) => setProjPath(e.target.value)}
            />
            <div className="jg-plans-actions">
              <button type="submit" className="jg-plans-btn jg-plans-btn--primary" disabled={busy}>
                Create
              </button>
              <button type="button" className="jg-plans-btn" onClick={() => setShowNewProj(false)}>
                Cancel
              </button>
            </div>
          </form>
        ) : null}
        <div className="jg-plans-list">
          {projects.length === 0 && !loading ? (
            <p className="jg-plans-muted">No projects yet. Create one to start a multi-step plan.</p>
          ) : (
            projects.map((p) => (
              <button
                key={p.id}
                type="button"
                className="jg-plans-proj-btn"
                aria-current={p.id === selectedId ? 'true' : undefined}
                onClick={() => onOpenProject(p.id, p.name)}
              >
                <span>{p.name}</span>
                {p.root_path ? <span className="jg-plans-muted">{p.root_path}</span> : null}
              </button>
            ))
          )}
        </div>
      </aside>}

      {!projectsOnly && <section className="jg-plans-main" aria-label="Project Plans and Goals">
        {!projectId && <ActiveGoalsPanel />}

        <div className="jg-plans-head">
          <div>
            <h2>{selectedProject ? selectedProject.name + ' — Plans' : 'Projects & Plans'}</h2>
            {selectedProject?.description ? (
              <p className="jg-plans-muted">{selectedProject.description}</p>
            ) : null}
          </div>
          <div className="jg-plans-actions">
            {selectedProject ? (
              <>
                <button
                  type="button"
                  className="jg-plans-btn jg-plans-btn--primary"
                  onClick={() => setShowNewPlan((v) => !v)}
                  disabled={busy}
                >
                  <Plus size={13} /> New Plan
                </button>
                <button
                  type="button"
                  className="jg-plans-btn"
                  onClick={() => void handleResumeProject()}
                  disabled={busy}
                >
                  <Play size={13} /> Resume
                </button>
              </>
            ) : null}
            <button
              type="button"
              className="jg-plans-btn"
              onClick={() => void refreshProjects()}
              disabled={loading || busy}
            >
              <RefreshCw size={13} /> Refresh
            </button>
          </div>
        </div>

        {notice ? <div className="jg-plans-notice" role="status">{notice}</div> : null}
        {error ? <div className="jg-plans-notice" role="alert">{error}</div> : null}

        {showNewPlan && selectedProject ? (
          <form className="jg-plans-form" onSubmit={(e) => void handleCreatePlan(e)}>
            <input
              type="text"
              placeholder="Plan title"
              value={planTitle}
              onChange={(e) => setPlanTitle(e.target.value)}
            />
            <input
              type="text"
              placeholder="Owner agent (optional, e.g. systems_principal)"
              value={planOwner}
              onChange={(e) => setPlanOwner(e.target.value)}
            />
            <textarea
              rows={2}
              placeholder="Objective (auto-planned if no manual steps provided)"
              value={planObjective}
              onChange={(e) => setPlanObjective(e.target.value)}
            />
            <textarea
              rows={4}
              placeholder="Manual steps (one step per line, optional)"
              value={planStepsText}
              onChange={(e) => setPlanStepsText(e.target.value)}
            />
            <div className="jg-plans-actions">
              <button type="submit" className="jg-plans-btn jg-plans-btn--primary" disabled={busy}>
                Create Plan
              </button>
              <button type="button" className="jg-plans-btn" onClick={() => setShowNewPlan(false)}>
                Cancel
              </button>
            </div>
          </form>
        ) : null}

        {loading && !plansData ? (
          <p className="jg-plans-muted">Loading plans…</p>
        ) : !selectedProject ? (
          <p className="jg-plans-muted">{projectId ? 'Project unavailable.' : 'Select a project to view or create a plan.'}</p>
        ) : plans.length === 0 ? (
          <p className="jg-plans-muted">No plans for this project yet. Click &ldquo;New Plan&rdquo; to create one.</p>
        ) : (
          plans.map((plan) => {
            const planState = plan.state || plan.status || 'suggested';
            const actions = visiblePlanActions(planState);
            const prog = computePlanProgress(plan);
            const planIsActive = planState.trim().toLowerCase() === 'active';
            return (
              <article key={plan.id} className="jg-plans-card">
                <div className="jg-plans-card-head">
                  <div>
                    <strong>{plan.title || plan.id}</strong>
                    <span className="jg-plans-muted" style={{ marginLeft: 8 }}>
                      {planState}
                      {plan.owner ? ' · ' + plan.owner : ''}
                    </span>
                  </div>
                  <div className="jg-plans-actions">
                    {actions.canRun ? (
                      <button type="button" className="jg-plans-btn" disabled={busy || !plan.id} onClick={() => void handlePlanAction(plan.id, 'run')}>
                        <CheckCircle2 size={12} /> Approve &amp; Run
                      </button>
                    ) : null}
                    {actions.canDismiss ? (
                      <button type="button" className="jg-plans-btn" disabled={busy || !plan.id} onClick={() => void handlePlanAction(plan.id, 'dismiss')}>
                        <Trash2 size={12} /> Dismiss
                      </button>
                    ) : null}
                    {actions.canResume ? (
                      <button type="button" className="jg-plans-btn" disabled={busy || !plan.id} onClick={() => void handlePlanAction(plan.id, 'resume')}>
                        <Play size={12} /> Resume
                      </button>
                    ) : null}
                    {actions.canPause ? (
                      <button type="button" className="jg-plans-btn" disabled={busy || !plan.id} onClick={() => void handlePlanAction(plan.id, 'pause')}>
                        <Pause size={12} /> Pause
                      </button>
                    ) : null}
                    {actions.canCancel ? (
                      <button type="button" className="jg-plans-btn" disabled={busy || !plan.id} onClick={() => void handlePlanAction(plan.id, 'cancel')}>
                        <XCircle size={12} /> Cancel
                      </button>
                    ) : null}
                  </div>
                </div>

                {prog.total > 0 ? (
                  <div className="jg-plans-progress" aria-label="Step progress">
                    <div className="jg-plans-progress-track">
                      <div className="jg-plans-progress-fill" style={{ width: prog.percent + '%' }} />
                    </div>
                    <span className="jg-plans-muted">
                      {prog.done}/{prog.total} done ({prog.percent}%)
                      {prog.verified > 0 ? ' · ' + prog.verified + ' verified' : ''}
                    </span>
                  </div>
                ) : null}

                {plan.reason ? <p className="jg-plans-muted">{plan.reason}</p> : null}

                {Array.isArray(plan.steps) && plan.steps.length > 0 ? (
                  <ol className="jg-plans-steps">
                    {plan.steps.map((s) => {
                      const delivBadge = stepDeliverableStatus(s);
                      const canVerify = planIsActive && Boolean(s.id) && s.state.trim().toLowerCase() === 'working';
                      return (
                        <li key={s.id || s.title} className="jg-plans-step-item">
                          <div className="jg-plans-step-row">
                            <span>
                              <strong>{s.title}</strong>{' '}
                              <span className="jg-plans-muted">
                                ({s.state}{s.owner ? ' · ' + s.owner : ''})
                              </span>
                            </span>
                            <span className="jg-plans-actions">
                              {delivBadge ? (
                                <span className={'jg-plans-badge jg-plans-badge--' + delivBadge.kind}>
                                  {delivBadge.label}
                                </span>
                              ) : null}
                              {canVerify ? (
                                <button
                                  type="button"
                                  className="jg-plans-btn"
                                  disabled={busy}
                                  onClick={() => {
                                    setVerifyingStepId(verifyingStepId === s.id ? null : s.id);
                                    setVerifySummary('');
                                  }}
                                >
                                  <ShieldCheck size={12} /> Verify Step
                                </button>
                              ) : null}
                            </span>
                          </div>
                          {Array.isArray(s.deliverables) && s.deliverables.length > 0 ? (
                            <div className="jg-plans-deliverables">
                              {s.deliverables.map((d) => (
                                <code key={d} className="jg-plans-artifact">{d}</code>
                              ))}
                            </div>
                          ) : null}
                          {verifyingStepId === s.id ? (
                            <div className="jg-plans-verify-row">
                              <input
                                type="text"
                                placeholder="Verification summary (optional)"
                                value={verifySummary}
                                onChange={(e) => setVerifySummary(e.target.value)}
                              />
                              <button
                                type="button"
                                className="jg-plans-btn jg-plans-btn--primary"
                                disabled={busy}
                                onClick={() => void handleVerifyStep(s.id)}
                              >
                                Confirm Verify
                              </button>
                            </div>
                          ) : null}
                        </li>
                      );
                    })}
                  </ol>
                ) : null}
              </article>
            );
          })
        )}
      </section>}
    </div>
  );
}
