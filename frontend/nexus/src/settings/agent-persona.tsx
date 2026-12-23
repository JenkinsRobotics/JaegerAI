import { useEffect, useState } from 'react';
import type { AgentIdentityProfile } from '../gateway/types';
import type { TabProps } from './shared';

const EMPTY_FORM: AgentIdentityProfile = {
  ai_name: '',
  owner_name: '',
  mission: '',
  personality: '',
  custom_instructions: '',
};

export function AgentPersonaEditor({ gateway }: Pick<TabProps, 'gateway'>) {
  const [form, setForm] = useState<AgentIdentityProfile>(EMPTY_FORM);
  const [saved, setSaved] = useState<AgentIdentityProfile>(EMPTY_FORM);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState('');
  const [error, setError] = useState('');

  useEffect(() => {
    let live = true;
    async function load() {
      setLoading(true);
      setError('');
      try {
        if (!gateway.getIdentity) {
          if (live) setError('Persona editing is unavailable on this gateway.');
          return;
        }
        const res = await gateway.getIdentity();
        if (!live) return;
        setForm(res.identity);
        setSaved(res.identity);
      } catch (err) {
        if (live) setError(err instanceof Error ? err.message : 'Could not load agent persona.');
      } finally {
        if (live) setLoading(false);
      }
    }
    void load();
    return () => {
      live = false;
    };
  }, [gateway]);

  const dirty =
    form.ai_name !== saved.ai_name ||
    form.owner_name !== saved.owner_name ||
    form.mission !== saved.mission ||
    form.personality !== saved.personality ||
    form.custom_instructions !== saved.custom_instructions;

  async function save(e: React.FormEvent) {
    e.preventDefault();
    if (!gateway.updateIdentity || busy) return;
    setBusy(true);
    setNotice('');
    setError('');
    try {
      const res = await gateway.updateIdentity({
        ai_name: form.ai_name.trim(),
        owner_name: form.owner_name.trim(),
        mission: form.mission.trim(),
        personality: form.personality.trim(),
        custom_instructions: form.custom_instructions.trim(),
      });
      setForm(res.identity);
      setSaved(res.identity);
      setNotice('Saved. Applies on the next chat turn with no gateway restart.');
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not save persona.');
    } finally {
      setBusy(false);
    }
  }

  async function resetToDefault() {
    if (!gateway.resetIdentityPersona || busy) return;
    setBusy(true);
    setNotice('');
    setError('');
    try {
      const res = await gateway.resetIdentityPersona();
      setForm(res.identity);
      setSaved(res.identity);
      setNotice('Persona reset to default. Applies on the next chat turn.');
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not reset persona.');
    } finally {
      setBusy(false);
    }
  }

  return (
    <section aria-labelledby="agent-persona-heading">
      <h2 id="agent-persona-heading">Persona &amp; System Prompt</h2>
      <p>
        Shape how your agent speaks and what it prioritizes. Saved to your local identity profile and applied on the next chat turn.
      </p>
      <form className="ns-card" onSubmit={(e) => void save(e)} style={{ display: 'flex', flexDirection: 'column', gap: 14, padding: 16 }}>
        {loading ? (
          <div className="ns-line" role="status">Loading persona…</div>
        ) : (
          <>
            <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(200px, 1fr))', gap: 12 }}>
              <label style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
                <strong>Agent name</strong>
                <input
                  type="text"
                  value={form.ai_name}
                  disabled={busy}
                  maxLength={80}
                  placeholder="Jaeger"
                  onChange={(e) => { setForm({ ...form, ai_name: e.target.value }); setNotice(''); }}
                />
              </label>
              <label style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
                <strong>Your name</strong>
                <input
                  type="text"
                  value={form.owner_name}
                  disabled={busy}
                  maxLength={80}
                  placeholder="Your name"
                  onChange={(e) => { setForm({ ...form, owner_name: e.target.value }); setNotice(''); }}
                />
              </label>
            </div>

            <label style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
              <strong>Mission</strong>
              <textarea
                rows={3}
                value={form.mission}
                disabled={busy}
                maxLength={1200}
                placeholder="What this agent helps you accomplish."
                onChange={(e) => { setForm({ ...form, mission: e.target.value }); setNotice(''); }}
              />
            </label>

            <label style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
              <strong>Style &amp; tone</strong>
              <textarea
                rows={3}
                value={form.personality}
                disabled={busy}
                maxLength={1200}
                placeholder="How the agent should communicate (direct, calm, concise, etc.)."
                onChange={(e) => { setForm({ ...form, personality: e.target.value }); setNotice(''); }}
              />
            </label>

            <label style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
              <strong>Custom instructions</strong>
              <textarea
                rows={4}
                value={form.custom_instructions}
                disabled={busy}
                maxLength={4000}
                placeholder="Optional standing instructions included in every chat turn."
                onChange={(e) => { setForm({ ...form, custom_instructions: e.target.value }); setNotice(''); }}
              />
            </label>

            <div style={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: 10 }}>
              <button type="submit" disabled={busy || !dirty}>
                {busy ? 'Saving…' : 'Save persona'}
              </button>
              <button type="button" disabled={busy} onClick={() => void resetToDefault()}>
                Reset to default
              </button>
              {notice && <span role="status" style={{ fontSize: 13 }}>{notice}</span>}
              {error && <span role="alert" style={{ fontSize: 13, color: 'var(--aether-color-danger, #c43d3d)' }}>{error}</span>}
            </div>
          </>
        )}
      </form>
    </section>
  );
}
