import { useEffect, useState } from 'react';
import { api } from '../api';
type Rule = { rule_id: string; label: string; pattern: string };

export function PermissionRules() {
  const [rules, setRules] = useState<Rule[]>([]), [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const reload = () => api<{ rules: Rule[] }>('/workspace-api/v1/permissions/rules').then(v => setRules(v.rules));
  useEffect(() => { void reload().catch(e => setError(String(e))); }, []);
  async function revoke(id: string) {
    setBusy(true); setError('');
    try {
      const response = await fetch('/workspace-api/v1/permissions/rules/' + encodeURIComponent(id), { method: 'DELETE' });
      if (!response.ok) throw new Error((await response.json()).error || 'Could not revoke rule');
      await reload();
    } catch (e) { setError(String(e)); } finally { setBusy(false); }
  }
  return <section className="settings-section">
    <h2>Saved Gateway permissions</h2>
    <p>Rules you approved with “Always allow”. Revoke a rule to require approval again.</p>
    {error && <p role="alert">{error}</p>}
    {!rules.length && !error && <p>No saved rules.</p>}
    {rules.map(rule => <div className="setting-row" key={rule.rule_id}>
      <div><b>{rule.label}</b><p><code>{rule.pattern}</code></p></div>
      <button disabled={busy} onClick={() => void revoke(rule.rule_id)}>Revoke</button>
    </div>)}
  </section>;
}
