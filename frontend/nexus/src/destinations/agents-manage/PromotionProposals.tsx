import { useCallback, useEffect, useState } from 'react';
import {
  approvePromotionProposal,
  dismissPromotionProposal,
  listAssignments,
  listPromotionProposals,
  manualPromoteAssignment,
  type AssignmentSummary,
  type PromotionProposal,
} from '../../gateway/agentsManageClient.ts';
import { ViewEmptyState, ViewErrorState, ViewLoadingState } from '../../ui/ViewState.tsx';

export interface PromotionProposalsProps {
  onPromoted?: () => void;
}

export function PromotionProposals({ onPromoted }: PromotionProposalsProps) {
  const [proposals, setProposals] = useState<PromotionProposal[]>([]);
  const [assignments, setAssignments] = useState<AssignmentSummary[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [busyId, setBusyId] = useState('');

  const [manualAssignmentId, setManualAssignmentId] = useState('');
  const [manualName, setManualName] = useState('');
  const [manualRole, setManualRole] = useState('');

  const load = useCallback(async () => {
    setLoading(true);
    setError('');
    try {
      const [propList, asgList] = await Promise.all([
        listPromotionProposals('pending'),
        listAssignments({ limit: 50 }).catch(() => [] as AssignmentSummary[]),
      ]);
      setProposals(propList);
      setAssignments(asgList);
      if (asgList.length > 0 && !manualAssignmentId) {
        setManualAssignmentId(asgList[0].assignment_id);
      }
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : 'Could not load promotion proposals.');
    } finally {
      setLoading(false);
    }
  }, [manualAssignmentId]);

  useEffect(() => {
    void load();
  }, [load]);

  async function handleApprove(p: PromotionProposal) {
    setBusyId(p.proposal_id);
    setError('');
    setNotice('');
    try {
      await approvePromotionProposal(p.proposal_id, {
        name: p.suggested_name || p.role_preset,
        role: p.role_preset,
      });
      setProposals((prev) => prev.filter((item) => item.proposal_id !== p.proposal_id));
      setNotice(`Promoted "${p.suggested_name || p.role_preset}" to a Teammate.`);
      onPromoted?.();
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : 'Could not approve promotion.');
    } finally {
      setBusyId('');
    }
  }

  async function handleDismiss(p: PromotionProposal) {
    setBusyId(p.proposal_id);
    setError('');
    setNotice('');
    try {
      await dismissPromotionProposal(p.proposal_id, 'dismissed_by_owner');
      setProposals((prev) => prev.filter((item) => item.proposal_id !== p.proposal_id));
      setNotice(`Dismissed proposal for "${p.role_preset}".`);
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : 'Could not dismiss proposal.');
    } finally {
      setBusyId('');
    }
  }

  async function handleManualPromote(e: React.FormEvent) {
    e.preventDefault();
    if (!manualAssignmentId || !manualName.trim()) return;
    setBusyId('manual');
    setError('');
    setNotice('');
    try {
      await manualPromoteAssignment(manualAssignmentId, {
        name: manualName.trim(),
        role: manualRole.trim() || undefined,
      });
      setNotice(`Promoted Worker assignment to Teammate "${manualName.trim()}".`);
      setManualName('');
      setManualRole('');
      onPromoted?.();
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : 'Could not promote Worker.');
    } finally {
      setBusyId('');
    }
  }

  return (
    <div className="jg-agents-form">
      <div>
        <h2>Promotion Proposals</h2>
        <p className="jg-agents-subtitle">
          A Worker is proposed for promotion to a Teammate after at least 3 passing jobs over 2 distinct days. You can also promote any Worker manually.
        </p>
      </div>

      {notice ? <p role="status">{notice}</p> : null}
      {error ? <ViewErrorState compact title="Promotions" message={error} onRetry={() => void load()} /> : null}
      {loading ? <ViewLoadingState compact title="Loading promotion proposals…" /> : null}

      {!loading && proposals.length === 0 ? (
        <ViewEmptyState
          compact
          title="No pending promotion proposals"
          description="Recurring Workers that pass 3+ evidenced jobs across 2+ days will appear here for your approval."
        />
      ) : (
        <div className="jg-agents-list">
          {proposals.map((p) => (
            <article key={p.proposal_id} className="jg-worker-card">
              <div className="jg-teammate-card-top">
                <div>
                  <strong>{p.suggested_name || p.role_preset}</strong>
                  <div className="jg-teammate-role">
                    Role: {p.role_preset} · {p.passing_count} passing jobs across {p.distinct_days} days
                  </div>
                </div>
                <div className="jg-agents-actions">
                  <button
                    type="button"
                    className="jg-agents-btn jg-agents-btn-primary"
                    disabled={busyId === p.proposal_id}
                    onClick={() => void handleApprove(p)}
                  >
                    Approve promotion
                  </button>
                  <button
                    type="button"
                    className="jg-agents-btn"
                    disabled={busyId === p.proposal_id}
                    onClick={() => void handleDismiss(p)}
                  >
                    Dismiss
                  </button>
                </div>
              </div>
              {p.tool_set && p.tool_set.length > 0 ? (
                <div className="jg-agents-subtitle">Scoped tools: {p.tool_set.join(', ')}</div>
              ) : null}
            </article>
          ))}
        </div>
      )}

      <section className="jg-agents-detail" aria-label="Manual Worker promotion">
        <h3>Promote a Worker manually</h3>
        <form className="jg-agents-form" onSubmit={(e) => void handleManualPromote(e)}>
          <label>
            Worker assignment
            <select
              value={manualAssignmentId}
              disabled={busyId === 'manual' || assignments.length === 0}
              onChange={(e) => setManualAssignmentId(e.target.value)}
            >
              {assignments.length === 0 ? (
                <option value="">No Worker assignments available</option>
              ) : (
                assignments.map((a) => (
                  <option key={a.assignment_id} value={a.assignment_id}>
                    {a.title || a.assignment_id} ({a.role_preset || a.agent_id} · {a.state})
                  </option>
                ))
              )}
            </select>
          </label>
          <label>
            New Teammate name
            <input
              type="text"
              required
              maxLength={80}
              placeholder="e.g. Release Auditor"
              value={manualName}
              disabled={busyId === 'manual'}
              onChange={(e) => setManualName(e.target.value)}
            />
          </label>
          <label>
            Role (optional)
            <input
              type="text"
              maxLength={120}
              placeholder="e.g. Verifies build and release artifacts"
              value={manualRole}
              disabled={busyId === 'manual'}
              onChange={(e) => setManualRole(e.target.value)}
            />
          </label>
          <div className="jg-agents-actions">
            <button
              type="submit"
              className="jg-agents-btn jg-agents-btn-primary"
              disabled={busyId === 'manual' || !manualAssignmentId || !manualName.trim()}
            >
              {busyId === 'manual' ? 'Promoting…' : 'Promote to Teammate'}
            </button>
          </div>
        </form>
      </section>
    </div>
  );
}
