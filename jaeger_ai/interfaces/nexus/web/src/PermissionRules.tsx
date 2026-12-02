import { useEffect, useState } from 'react';
import { RefreshCw, ShieldCheck, Trash2 } from 'lucide-react';

type PermissionRule = {
  rule_id: string;
  tool_name?: string;
  tool?: string;
  pattern: string;
  label?: string;
  note?: string;
  created_at?: number;
};

function fmtDate(ts?: number): string {
  if (!ts) return '—';
  try {
    return new Date(ts * 1000).toLocaleString([], { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' });
  } catch {
    return '—';
  }
}

export function PermissionRules() {
  const [rules, setRules] = useState<PermissionRule[]>([]);
  const [loading, setLoading] = useState(true);
  const [revoking, setRevoking] = useState<string | null>(null);
  const [error, setError] = useState('');

  const load = async () => {
    setLoading(true);
    try {
      const r = await fetch('/v1/permissions/rules');
      const d = await r.json();
      if (!r.ok || !d?.ok) {
        setError(d?.error || 'Could not load permission rules');
        return;
      }
      setRules(Array.isArray(d.rules) ? d.rules : []);
      setError('');
    } catch (e) {
      setError((e as Error).message || 'Network error');
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    void load();
  }, []);

  const revoke = async (ruleId: string) => {
    setRevoking(ruleId);
    setError('');
    try {
      const r = await fetch(`/v1/permissions/rules/${encodeURIComponent(ruleId)}`, { method: 'DELETE' });
      const d = await r.json().catch(() => ({}));
      if (!r.ok || !d?.ok) {
        setError(d?.error || 'Failed to revoke rule');
        return;
      }
      setRules(cur => cur.filter(item => item.rule_id !== ruleId));
    } catch (e) {
      setError((e as Error).message || 'Revoke failed');
    } finally {
      setRevoking(null);
    }
  };

  return (
    <div className="settings perm-rules-page">
      <section>
        <div className="perm-rules-head">
          <div>
            <h3><ShieldCheck size={16} aria-hidden="true" /> Saved &ldquo;Always Allow&rdquo; Permission Rules</h3>
            <p className="dim">
              Rules saved when you click <b>Always allow</b> on an approval card. Catastrophic commands (destructive shell ops, credential stores, financial/external sends) always remain gated.
            </p>
          </div>
          <button type="button" className="ghost" onClick={() => void load()} disabled={loading}>
            <RefreshCw size={14} aria-hidden="true" />
            <span>{loading ? 'Refreshing…' : 'Refresh'}</span>
          </button>
        </div>

        {error ? <div className="bot-dm-error">{error}</div> : null}

        {!loading && rules.length === 0 ? (
          <p className="dim">No saved Always Allow rules yet. Approve a tool with &ldquo;Always allow&rdquo; in Chat to add a scoped rule here.</p>
        ) : (
          <div className="perm-rules-list">
            {rules.map(rule => (
              <div key={rule.rule_id} className="perm-rule-row">
                <div className="perm-rule-main">
                  <div className="perm-rule-top">
                    <span className="perm-tool-badge">{rule.tool_name || rule.tool || 'tool'}</span>
                    <code className="perm-pattern">{rule.pattern}</code>
                  </div>
                  <div className="perm-rule-meta">
                    <span>Saved {fmtDate(rule.created_at)}</span>
                    {rule.label || rule.note ? <span>· {rule.label || rule.note}</span> : null}
                  </div>
                </div>
                <button
                  type="button"
                  className="ghost perm-revoke-btn"
                  disabled={revoking === rule.rule_id}
                  onClick={() => void revoke(rule.rule_id)}
                >
                  <Trash2 size={13} aria-hidden="true" />
                  <span>{revoking === rule.rule_id ? 'Revoking…' : 'Revoke'}</span>
                </button>
              </div>
            ))}
          </div>
        )}
      </section>
    </div>
  );
}
