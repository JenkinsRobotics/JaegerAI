import { ruleError } from './permission-pattern.ts';
import { useCallback, useEffect, useState, type FormEvent } from 'react';
import type { PermissionRule, PermissionRuleEffect, PermissionRuleSuggestion } from '../gateway/types';
import type { TabProps } from './shared';

function errorMessage(err: unknown, fallback: string): string {
  if (err instanceof Error && err.message.trim()) return err.message.trim();
  return fallback;
}

export default function Page({ gateway }: TabProps) {
  const [rules, setRules] = useState<PermissionRule[]>([]);
  const [suggestions, setSuggestions] = useState<PermissionRuleSuggestion[]>([]);
  const [minCount, setMinCount] = useState(2);
  const [loading, setLoading] = useState(true);
  const [busyId, setBusyId] = useState('');
  const [notice, setNotice] = useState('');
  const [error, setError] = useState('');
  const [filter, setFilter] = useState('');

  const [newPattern, setNewPattern] = useState('');
  const [newLabel, setNewLabel] = useState('');
  const [newEffect, setNewEffect] = useState<PermissionRuleEffect>('allow');

  const [editingId, setEditingId] = useState('');
  const [editPattern, setEditPattern] = useState('');
  const [editLabel, setEditLabel] = useState('');
  const [editEffect, setEditEffect] = useState<PermissionRuleEffect>('allow');

  const available = Boolean(gateway.listPermissionRules && gateway.createPermissionRule);

  const refresh = useCallback(async (threshold = minCount) => {
    if (!gateway.listPermissionRules) {
      setLoading(false);
      return;
    }
    setLoading(true);
    setError('');
    try {
      const [nextRules, nextSuggestions] = await Promise.all([
        gateway.listPermissionRules(),
        gateway.listPermissionRuleSuggestions
          ? gateway.listPermissionRuleSuggestions(threshold).catch(() => [])
          : Promise.resolve([]),
      ]);
      setRules(nextRules);
      setSuggestions(nextSuggestions);
    } catch (err) {
      setError(errorMessage(err, 'Failed to load permission rules.'));
    } finally {
      setLoading(false);
    }
  }, [gateway, minCount]);

  useEffect(() => {
    void refresh(minCount);
  }, [refresh, minCount]);

  async function handleCreate(e: FormEvent) {
    e.preventDefault();
    const pattern = newPattern.trim();
    if (!pattern || !gateway.createPermissionRule) return;
    const issue = ruleError(pattern);
    if (issue) { setNotice(''); setError(issue); return; }
    setBusyId('__create__');
    setError('');
    setNotice('');
    try {
      const created = await gateway.createPermissionRule({
        pattern,
        label: newLabel.trim(),
        effect: newEffect,
      });
      setNewPattern('');
      setNewLabel('');
      setNewEffect('allow');
      setNotice('Saved ' + created.effect + ' rule for ' + created.pattern + '.');
      await refresh(minCount);
    } catch (err) {
      setError(errorMessage(err, 'Failed to create permission rule.'));
    } finally {
      setBusyId('');
    }
  }

  async function handlePromoteSuggestion(s: PermissionRuleSuggestion, effect: PermissionRuleEffect) {
    if (!gateway.createPermissionRule) return;
    setBusyId('sug:' + s.pattern);
    setError('');
    setNotice('');
    try {
      const created = await gateway.createPermissionRule({
        toolName: s.toolName,
        pattern: s.pattern,
        label: s.label || ((effect === 'allow' ? 'Allow ' : 'Block ') + s.pattern),
        effect,
      });
      setNotice('Added ' + created.effect + ' rule for ' + created.pattern + '.');
      await refresh(minCount);
    } catch (err) {
      setError(errorMessage(err, 'Failed to save suggested rule.'));
    } finally {
      setBusyId('');
    }
  }

  function startEdit(rule: PermissionRule) {
    setEditingId(rule.ruleId);
    setEditPattern(rule.pattern);
    setEditLabel(rule.label);
    setEditEffect(rule.effect);
    setError('');
    setNotice('');
  }

  function cancelEdit() {
    setEditingId('');
    setEditPattern('');
    setEditLabel('');
  }

  async function handleSaveEdit(ruleId: string) {
    if (!gateway.updatePermissionRule) return;
    const pattern = editPattern.trim();
    const issue = ruleError(pattern);
    if (issue) { setNotice(''); setError(issue); return; }
    setBusyId(ruleId);
    setError('');
    setNotice('');
    try {
      const updated = await gateway.updatePermissionRule(ruleId, {
        pattern,
        label: editLabel.trim(),
        effect: editEffect,
      });
      setEditingId('');
      setNotice('Updated rule ' + updated.pattern + ' (' + updated.effect + ').');
      await refresh(minCount);
    } catch (err) {
      setError(errorMessage(err, 'Failed to update permission rule.'));
    } finally {
      setBusyId('');
    }
  }

  async function handleDelete(rule: PermissionRule) {
    if (!gateway.deletePermissionRule) return;
    setBusyId(rule.ruleId);
    setError('');
    setNotice('');
    try {
      await gateway.deletePermissionRule(rule.ruleId);
      if (editingId === rule.ruleId) cancelEdit();
      setNotice('Removed rule ' + rule.pattern + '.');
      await refresh(minCount);
    } catch (err) {
      setError(errorMessage(err, 'Failed to remove permission rule.'));
    } finally {
      setBusyId('');
    }
  }

  if (!available) {
    return (
      <section>
        <h2>Permission rules</h2>
        <div className="ns-card">
          <div className="ns-line">
            <p role="status">Permission rule management is unavailable on this gateway.</p>
          </div>
        </div>
      </section>
    );
  }

  const q = filter.trim().toLowerCase();
  const visibleRules = q
    ? rules.filter((r) => [r.pattern, r.label, r.toolName, r.effect].join(' ').toLowerCase().includes(q))
    : rules;

  return (
    <>
      {error && <p role="alert">{error}</p>}
      {notice && <p role="status">{notice}</p>}

      <section>
        <h2>Add permission rule</h2>
        <p>Allow or block specific tool patterns (for example <code>shell:pytest</code> or <code>write_file:/project/docs</code>). Use tool:* for all actions of one tool. A file path covers that path and its children. Block rules take priority.</p>
        <div className="ns-card">
          <form className="ns-line" onSubmit={(e) => void handleCreate(e)} style={{ gap: '8px' }}>
            <input
              type="text"
              aria-label="Rule pattern"
              placeholder="Pattern (e.g. shell:pytest)"
              value={newPattern}
              disabled={busyId === '__create__'}
              onChange={(e) => setNewPattern(e.target.value)}
              style={{ flex: '2 1 180px' }}
              required
            />
            <input
              type="text"
              aria-label="Rule label"
              placeholder="Label (optional)"
              value={newLabel}
              disabled={busyId === '__create__'}
              onChange={(e) => setNewLabel(e.target.value)}
              style={{ flex: '2 1 160px' }}
            />
            <select
              aria-label="Rule effect"
              value={newEffect}
              disabled={busyId === '__create__'}
              onChange={(e) => setNewEffect(e.target.value === 'block' ? 'block' : 'allow')}
            >
              <option value="allow">Allow</option>
              <option value="block">Block</option>
            </select>
            <button type="submit" disabled={busyId === '__create__' || !newPattern.trim()}>
              {busyId === '__create__' ? 'Saving…' : 'Add rule'}
            </button>
          </form>
        </div>
      </section>

      <section>
        <h2>Suggested from past approvals</h2>
        <p>Repeated local approvals mined from recent history. External-effect tools and destructive commands are never suggested.</p>
        <div className="ns-card">
          <div className="ns-line">
            <div>
              <strong>Minimum approvals</strong>
              <p>Only suggest patterns you have approved at least this many times.</p>
            </div>
            <div style={{ display: 'flex', gap: '8px', alignItems: 'center' }}>
              <select
                aria-label="Minimum approvals"
                value={String(minCount)}
                disabled={loading}
                onChange={(e) => setMinCount(Number(e.target.value) || 2)}
              >
                <option value="1">1+</option>
                <option value="2">2+</option>
                <option value="3">3+</option>
                <option value="5">5+</option>
              </select>
              <button type="button" disabled={loading} onClick={() => void refresh(minCount)}>
                {loading ? 'Refreshing…' : 'Refresh'}
              </button>
            </div>
          </div>

          {!loading && suggestions.length === 0 && (
            <div className="ns-line">
              <p>No new rule suggestions match the current threshold.</p>
            </div>
          )}

          {suggestions.map((s) => {
            const busy = busyId === 'sug:' + s.pattern;
            return (
              <div className="ns-line" key={s.pattern}>
                <div>
                  <strong><code>{s.pattern}</code></strong>
                  <p>
                    {s.label ? s.label + ' · ' : ''}Approved {s.approvedCount} {s.approvedCount === 1 ? 'time' : 'times'}
                  </p>
                  {s.samplePrompts.length > 0 && (
                    <small>{s.samplePrompts[0]}</small>
                  )}
                </div>
                <div style={{ display: 'flex', gap: '8px' }}>
                  <button type="button" disabled={busy} onClick={() => void handlePromoteSuggestion(s, 'allow')}>
                    {busy ? 'Saving…' : 'Allow'}
                  </button>
                  <button type="button" disabled={busy} onClick={() => void handlePromoteSuggestion(s, 'block')}>
                    Block
                  </button>
                </div>
              </div>
            );
          })}
        </div>
      </section>

      <section>
        <h2>Saved rules ({rules.length})</h2>
        <p>Persistent owner rules evaluated before prompting for tool approval.</p>
        <div className="ns-card">
          <div className="ns-line">
            <input
              type="search"
              aria-label="Filter permission rules"
              placeholder="Filter rules by pattern, label, or tool…"
              value={filter}
              onChange={(e) => setFilter(e.target.value)}
              style={{ flex: 1 }}
            />
          </div>

          {loading && rules.length === 0 && (
            <div className="ns-line">
              <p role="status">Loading permission rules…</p>
            </div>
          )}

          {!loading && visibleRules.length === 0 && (
            <div className="ns-line">
              <p>{rules.length === 0 ? 'No saved permission rules yet.' : 'No rules match your filter.'}</p>
            </div>
          )}

          {visibleRules.map((rule) => {
            const isEditing = editingId === rule.ruleId;
            const busy = busyId === rule.ruleId;
            if (isEditing) {
              return (
                <div className="ns-line" key={rule.ruleId} style={{ gap: '8px' }}>
                  <input
                    type="text"
                    aria-label="Edit pattern"
                    value={editPattern}
                    disabled={busy}
                    onChange={(e) => setEditPattern(e.target.value)}
                    style={{ flex: '2 1 180px' }}
                  />
                  <input
                    type="text"
                    aria-label="Edit label"
                    placeholder="Label"
                    value={editLabel}
                    disabled={busy}
                    onChange={(e) => setEditLabel(e.target.value)}
                    style={{ flex: '2 1 160px' }}
                  />
                  <select
                    aria-label="Edit effect"
                    value={editEffect}
                    disabled={busy}
                    onChange={(e) => setEditEffect(e.target.value === 'block' ? 'block' : 'allow')}
                  >
                    <option value="allow">Allow</option>
                    <option value="block">Block</option>
                  </select>
                  <button type="button" disabled={busy || !editPattern.trim()} onClick={() => void handleSaveEdit(rule.ruleId)}>
                    {busy ? 'Saving…' : 'Save'}
                  </button>
                  <button type="button" disabled={busy} onClick={cancelEdit}>Cancel</button>
                </div>
              );
            }
            return (
              <div className="ns-line" key={rule.ruleId}>
                <div>
                  <strong>
                    <code>{rule.pattern}</code>{' '}
                    <small style={{ display: 'inline', textTransform: 'uppercase', letterSpacing: '0.04em' }}>
                      [{rule.effect}]
                    </small>
                  </strong>
                  <p>{rule.label || ('Tool: ' + rule.toolName)}</p>
                </div>
                <div style={{ display: 'flex', gap: '8px' }}>
                  {gateway.updatePermissionRule && (
                    <button type="button" disabled={busy} onClick={() => startEdit(rule)}>Edit</button>
                  )}
                  {gateway.deletePermissionRule && (
                    <button type="button" disabled={busy} onClick={() => void handleDelete(rule)}>
                      {busy ? 'Removing…' : 'Delete'}
                    </button>
                  )}
                </div>
              </div>
            );
          })}
        </div>
      </section>
    </>
  );
}
