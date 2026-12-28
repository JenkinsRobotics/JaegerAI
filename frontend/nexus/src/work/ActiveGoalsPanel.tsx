import { useEffect, useState } from 'react';
import { CheckCircle2, Pause, Play, Plus, RefreshCw, Target } from 'lucide-react';
import {
  createGoal,
  listGoals,
  updateGoal,
  type GoalStatus,
  type PersistentGoal,
} from '../gateway/goals.ts';

export function ActiveGoalsPanel() {
  const [goals, setGoals] = useState<PersistentGoal[]>([]);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [showNew, setShowNew] = useState(false);
  const [title, setTitle] = useState('');
  const [domain, setDomain] = useState('engineering');
  const [notes, setNotes] = useState('');

  async function refresh() {
    setLoading(true);
    setError(null);
    try {
      const all = await listGoals();
      setGoals(all.filter((g) => g.status !== 'completed' && g.status !== 'abandoned'));
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : 'Unable to load goals');
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    void refresh();
  }, []);

  async function handleCreate(e: React.FormEvent) {
    e.preventDefault();
    if (!title.trim()) return;
    setBusy(true);
    setError(null);
    try {
      await createGoal({
        title: title.trim(),
        domain: domain.trim() || 'engineering',
        notes: notes.trim() || undefined,
        status: 'active',
      });
      setTitle('');
      setNotes('');
      setShowNew(false);
      await refresh();
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : 'Failed to create goal');
    } finally {
      setBusy(false);
    }
  }

  async function handleStatus(goalId: string, status: GoalStatus) {
    setBusy(true);
    setError(null);
    try {
      await updateGoal(goalId, { status });
      await refresh();
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : 'Failed to update goal');
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="jg-goals-panel" aria-label="Persistent Goals">
      <div className="jg-plans-head">
        <h3 className="jg-goals-title">
          <Target size={14} /> Active Goals ({goals.length})
        </h3>
        <div className="jg-plans-actions">
          <button
            type="button"
            className="jg-plans-btn"
            onClick={() => setShowNew((v) => !v)}
            disabled={busy}
          >
            <Plus size={12} /> New Goal
          </button>
          <button
            type="button"
            className="jg-plans-btn"
            onClick={() => void refresh()}
            disabled={loading || busy}
          >
            <RefreshCw size={12} />
          </button>
        </div>
      </div>

      {error ? <div className="jg-plans-notice" role="alert">{error}</div> : null}

      {showNew ? (
        <form className="jg-plans-form" onSubmit={(e) => void handleCreate(e)}>
          <input
            type="text"
            placeholder="Persistent goal title"
            value={title}
            onChange={(e) => setTitle(e.target.value)}
            required
          />
          <input
            type="text"
            placeholder="Domain (e.g. engineering, business)"
            value={domain}
            onChange={(e) => setDomain(e.target.value)}
          />
          <input
            type="text"
            placeholder="Notes (optional)"
            value={notes}
            onChange={(e) => setNotes(e.target.value)}
          />
          <div className="jg-plans-actions">
            <button type="submit" className="jg-plans-btn jg-plans-btn--primary" disabled={busy}>
              Save Goal
            </button>
            <button type="button" className="jg-plans-btn" onClick={() => setShowNew(false)}>
              Cancel
            </button>
          </div>
        </form>
      ) : null}

      {loading && goals.length === 0 ? (
        <p className="jg-plans-muted">Loading persistent goals…</p>
      ) : goals.length === 0 ? (
        <p className="jg-plans-muted">No active persistent goals. Use /goal in chat or click &ldquo;New Goal&rdquo;.</p>
      ) : (
        <ul className="jg-goals-list">
          {goals.map((g) => (
            <li key={g.goal_id} className="jg-goals-item">
              <div className="jg-goals-item-main">
                <strong>{g.title}</strong>
                <span className="jg-plans-muted">
                  {g.status} · {g.domain} · P{g.priority}
                </span>
                {g.notes ? <p className="jg-plans-muted">{g.notes}</p> : null}
              </div>
              <div className="jg-plans-actions">
                {g.status === 'active' ? (
                  <button
                    type="button"
                    className="jg-plans-btn"
                    disabled={busy}
                    onClick={() => void handleStatus(g.goal_id, 'paused')}
                  >
                    <Pause size={11} /> Pause
                  </button>
                ) : (
                  <button
                    type="button"
                    className="jg-plans-btn"
                    disabled={busy}
                    onClick={() => void handleStatus(g.goal_id, 'active')}
                  >
                    <Play size={11} /> Resume
                  </button>
                )}
                <button
                  type="button"
                  className="jg-plans-btn"
                  disabled={busy}
                  onClick={() => void handleStatus(g.goal_id, 'completed')}
                >
                  <CheckCircle2 size={11} /> Complete
                </button>
              </div>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
