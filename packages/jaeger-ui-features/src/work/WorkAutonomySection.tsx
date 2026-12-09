import { Activity, Bot } from "lucide-react";
import { WorkGrantsPanel, type StandingGrant } from "./WorkGrantsPanel";
import {
  Status,
  relTime,
  type AutoDreamState,
  type AutonomyConfig,
  type CognitionState,
  type DecisionDigest,
} from "./workTypes";

export function WorkAutonomySection({
  autonomy,
  autodream,
  autoBusy,
  standingGrants,
  digest,
  needsDecisionCount,
  updateAutonomy,
  decideProposal,
  toggleGrant,
  onCoachDraft,
}: {
  autonomy: CognitionState["autonomy"] | null;
  autodream: AutoDreamState | null;
  autoBusy: boolean;
  standingGrants: StandingGrant[];
  digest: DecisionDigest | null;
  needsDecisionCount: number;
  updateAutonomy: (patch: Record<string, unknown>, message?: string) => Promise<void>;
  decideProposal: (proposalId: string, decision: "approve" | "reject") => Promise<void>;
  toggleGrant: (grant: StandingGrant) => Promise<void>;
  onCoachDraft: (text: string) => void;
}) {
  const cfg: AutonomyConfig | undefined = autonomy?.config;
  return (
    <>
      {cfg && (
        <section className="work-card work-autonomy" aria-labelledby="autonomy-cadence-title">
          <div className="work-autonomy-head">
            <div className="work-autonomy-title">
              <Bot size={18} aria-hidden="true" />
              <h2 id="autonomy-cadence-title">Autonomy &amp; Fair-Share Cadence</h2>
              <Status value={cfg.enabled ? "active" : "paused"} />
            </div>
            <span className="work-pill">Weighted rotation · max 2 consecutive ticks/goal</span>
          </div>

          <div className="work-cadence-grid">
            <label className="work-field">
              <span>Auto-create goals &amp; tasks</span>
              <select
                aria-label="Goal auto-creation frequency"
                disabled={autoBusy}
                value={cfg.auto_goal_mode || "balanced"}
                onChange={(e) => void updateAutonomy({ auto_goal_mode: e.target.value }, `Auto-goal mode set to ${e.target.value}.`)}
              >
                <option value="proactive">Proactive (5m cooldown · max 12)</option>
                <option value="balanced">Balanced (10m cooldown · max 8)</option>
                <option value="conservative">Conservative (30m cooldown · max 5)</option>
                <option value="manual">Manual only (/goal or Work tab)</option>
              </select>
            </label>
            <label className="work-field">
              <span>Goal step cooldown</span>
              <select
                aria-label="Autonomous step cooldown"
                disabled={autoBusy}
                value={String(Math.round(cfg.cooldown_s))}
                onChange={(e) => void updateAutonomy({ cooldown_s: Number(e.target.value) }, "Step cooldown updated.")}
              >
                <option value="30">Continuous (30 sec)</option>
                <option value="60">Fast (1 min)</option>
                <option value="180">Every 3 min</option>
                <option value="300">Every 5 min</option>
                <option value="600">Every 10 min</option>
                <option value="900">Every 15 min</option>
                <option value="1800">Every 30 min</option>
                <option value="3600">Every 60 min</option>
              </select>
            </label>
            <label className="work-field">
              <span>Max bursts / hour</span>
              <select
                aria-label="Maximum autonomous actions per hour"
                disabled={autoBusy}
                value={String(cfg.max_actions_per_hour)}
                onChange={(e) => void updateAutonomy({ max_actions_per_hour: Number(e.target.value) }, "Hourly action budget updated.")}
              >
                <option value="2">2 / hour</option>
                <option value="4">4 / hour</option>
                <option value="6">6 / hour</option>
                <option value="8">8 / hour</option>
                <option value="10">10 / hour</option>
                <option value="12">12 / hour</option>
                <option value="20">20 / hour</option>
                <option value="24">24 / hour</option>
                <option value="30">30 / hour (Zero-Downtime)</option>
              </select>
            </label>
            <label className="work-field">
              <span>AutoDream housekeeping</span>
              <select
                aria-label="AutoDream maintenance interval"
                disabled={autoBusy}
                value={String(Math.round(cfg.maintenance_interval_s || 7200))}
                onChange={(e) => void updateAutonomy({ maintenance_interval_s: Number(e.target.value) }, "AutoDream interval updated.")}
              >
                <option value="3600">Every 1 hour</option>
                <option value="7200">Every 2 hours</option>
                <option value="14400">Every 4 hours</option>
                <option value="21600">Every 6 hours</option>
              </select>
            </label>
          </div>

          {(autodream?.pending_proposals?.length ?? 0) > 0 && (
            <div className="work-subblock">
              <h3>Pending AutoDream Skill Proposals ({autodream!.pending_proposals!.length})</h3>
              {autodream!.pending_proposals!.map((prop) => (
                <div key={prop.proposal_id} className="work-proposal">
                  <div>
                    <strong>{prop.title}</strong> <span className="work-pill">{prop.slug}</span>
                    <p>{prop.rationale}</p>
                  </div>
                  <div className="work-actions">
                    <button type="button" className="ghost" disabled={autoBusy} onClick={() => void decideProposal(prop.proposal_id, "approve")}>Approve</button>
                    <button type="button" className="ghost" disabled={autoBusy} onClick={() => void decideProposal(prop.proposal_id, "reject")}>Reject</button>
                  </div>
                </div>
              ))}
            </div>
          )}
        </section>
      )}

      <div className="work-grid">
        <WorkGrantsPanel grants={standingGrants} busy={autoBusy} onToggle={(grant) => void toggleGrant(grant)} />
        <section className="work-card" aria-labelledby="work-digest-title">
          <h2 id="work-digest-title"><Activity size={17} aria-hidden="true" /> Owner Decision Digest ({needsDecisionCount})</h2>
          {(digest?.needs_decision_cards?.length ?? 0) > 0 && (
            <div className="work-grant-list">
              {digest!.needs_decision_cards!.map((c) => (
                <div key={c.card_id} className="work-proposal">
                  <div>
                    <strong>{c.title}</strong>
                    {c.notes && <p>{c.notes.slice(0, 180)}</p>}
                  </div>
                  <button
                    type="button"
                    className="work-mini-btn"
                    onClick={() => onCoachDraft(`Let's resolve this decision item: "${c.title}"`)}
                  >
                    Decide in Chat
                  </button>
                </div>
              ))}
            </div>
          )}
          {(digest?.needs_decision_cards?.length ?? 0) === 0 && (digest?.pending_approvals?.length ?? 0) === 0 && (
            <p className="work-empty">Nothing blocked on your approval right now.</p>
          )}
          {(autonomy?.recent_actions?.length ?? 0) > 0 && (
            <details className="work-subblock" open>
              <summary>Recent autonomous journal ({autonomy!.recent_actions.length})</summary>
              <ul className="work-activity-list">
                {autonomy!.recent_actions.slice(0, 14).map((act) => (
                  <li key={act.action_id}>
                    <span className="work-pill">{act.kind.replaceAll("_", " ")}</span>
                    <span className="work-act-text">{act.summary}</span>
                    <span className="work-act-time">{relTime(act.created_at)}</span>
                  </li>
                ))}
              </ul>
            </details>
          )}
        </section>
      </div>
    </>
  );
}
