import { ShieldCheck } from "lucide-react";

export type StandingGrant = {
  scope: string;
  description: string;
  enabled: boolean;
};

export function WorkGrantsPanel({
  grants,
  busy,
  onToggle,
}: {
  grants: StandingGrant[];
  busy: boolean;
  onToggle: (grant: StandingGrant) => void;
}) {
  return (
    <section className="work-card" aria-labelledby="work-grants-title">
      <h2 id="work-grants-title">
        <ShieldCheck size={17} aria-hidden="true" /> Standing Grants ({grants.filter((grant) => grant.enabled).length} active)
      </h2>
      <p className="work-empty" style={{ margin: "0 0 10px" }}>
        Pre-authorized reversible Tier 1/2 scopes so autonomous workers never stall while you are away. Tier-3 destructive or external side effects still fail closed.
      </p>
      {grants.length === 0 ? (
        <p className="work-empty">No standing grants configured yet.</p>
      ) : (
        <div className="work-grant-list">
          {grants.map((grant) => {
            const status = grant.enabled ? "active" : "paused";
            const scopeId = `work-grant-scope-${grant.scope}`;
            return (
              <div key={grant.scope} className="work-proposal">
                <div>
                  <strong id={scopeId}>{grant.scope.replaceAll("_", " ")}</strong>{" "}
                  <span className="work-status" data-status={status}>{status}</span>
                  <p>{grant.description}</p>
                </div>
                <button
                  type="button"
                  className="work-mini-btn"
                  id={`work-grant-${grant.scope}`}
                  aria-describedby={scopeId}
                  disabled={busy}
                  onClick={() => onToggle(grant)}
                >
                  {grant.enabled ? "Disable" : "Enable"}
                </button>
              </div>
            );
          })}
        </div>
      )}
    </section>
  );
}
