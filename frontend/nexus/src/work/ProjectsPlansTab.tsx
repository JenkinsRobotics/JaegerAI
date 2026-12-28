import { useEffect, useState } from 'react';
import { CheckCircle2, Pause, Play, Plus, RefreshCw, XCircle } from 'lucide-react';
import {
  actOnProjectPlan,
  createProject,
  createProjectPlan,
  getProjectPlans,
  listProjects,
  resumeProject,
  visiblePlanActions,
  type ProjectPlanAction,
  type ProjectPlanRecord,
  type ProjectPlansResponse,
  type ProjectRecord,
} from '../gateway/projectsPlans.ts';
import './work-tabs.css';

export function ProjectsPlansTab() {
  const [projects, setProjects] = useState<ProjectRecord[]>([]);
  const [selectedId, setSelectedId] = useState<string>('');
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

  async function refreshProjects(preferId?: string) {
    setLoading(true);
    setError(null);
    try {
      const list = await listProjects();
      setProjects(list);
      const target = preferId || selectedId || list[0]?.id || '';
      setSelectedId(target);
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
    setSelectedId(id);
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
      await refreshProjects(created.id);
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
    if (!planId) {
      setError('This plan has no id, so the action cannot be sent.');
      return;
    }
    setBusy(true);
    setError(null);
    try {
      await actOnProjectPlan(selectedId, planId, action);
      setNotice('Plan ' + action + ' applied.');
      await selectProject(selectedId);
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : 'Plan action failed');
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
      setError(err instanceof Error ? err.message : 'Resume failed');
    } finally {
      setBusy(false);
    }
  }

  const selectedProject = projects.find((p) => p.id === selectedId) ?? null;
  const plans: ProjectPlanRecord[] = Array.isArray(plansData?.summary?.plans) ? plansData!.summary.plans! : [];

  return (
    <div className="jg-plans-wrap">
      <aside className="jg-plans-rail" aria-label="Projects">
        <div className="jg-plans-head">
          <h2>Projects</h2>
          <button
            type="button"
            className="jg-plans-btn"
            onClick={() => setShowNewProj((v) => !v)}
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
              placeholder="Workspace path (optional)"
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
            <p className="jg-plans-muted">No projects yet. Create one to manage multi-step plans.</p>
          ) : (
            projects.map((p) => (
              <button
                key={p.id}
                type="button"
                className="jg-plans-proj-btn"
                aria-current={p.id === selectedId ? 'true' : undefined}
                onClick={() => void selectProject(p.id)}
              >
                <strong>{p.name}</strong>
                {p.root_path ? <span className="jg-plans-muted">{p.root_path}</span> : null}
              </button>
            ))
          )}
        </div>
      </aside>

      <section className="jg-plans-main" aria-label="Project plans">
        <div className="jg-plans-head">
          <div>
            <h3>{selectedProject ? selectedProject.name + ' · Plans' : 'Projects & Plans'}</h3>
            <p className="jg-plans-muted">
              Multi-step execution plans backed by <code>/v1/projects/&#123;id&#125;/plans</code>.
            </p>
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
              onClick={() => void refreshProjects(selectedId)}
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
          <p className="jg-plans-muted">Select a project on the left to inspect or create multi-step plans.</p>
        ) : plans.length === 0 ? (
          <p className="jg-plans-muted">No plans for this project yet. Click &ldquo;New Plan&rdquo; to create one.</p>
        ) : (
          plans.map((plan) => (
            <article key={plan.id} className="jg-plans-card">
              <div className="jg-plans-card-head">
                <div>
                  <strong>{plan.title || plan.id}</strong>
                  <span className="jg-plans-muted" style={{ marginLeft: 8 }}>
                    {plan.state || plan.status || 'draft'}
                    {plan.owner ? ' · ' + plan.owner : ''}
                  </span>
                </div>
                {(() => {
                  const actions = visiblePlanActions(plan.state || plan.status);
                  return (
                    <div className="jg-plans-actions">
                      {actions.canRun ? (
                        <button type="button" className="jg-plans-btn" disabled={busy || !plan.id} onClick={() => void handlePlanAction(plan.id, 'run')}>
                          <CheckCircle2 size={12} /> Approve &amp; Run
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
                  );
                })()}
              </div>
              {plan.reason ? <p className="jg-plans-muted">{plan.reason}</p> : null}
              {Array.isArray(plan.steps) && plan.steps.length > 0 ? (
                <ol className="jg-plans-steps">
                  {plan.steps.map((s) => (
                    <li key={s.id}>
                      <strong>{s.title}</strong>{' '}
                      <span className="jg-plans-muted">({s.state}{s.owner ? ' · ' + s.owner : ''})</span>
                    </li>
                  ))}
                </ol>
              ) : null}
            </article>
          ))
        )}
      </section>
    </div>
  );
}
