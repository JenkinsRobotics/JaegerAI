/** instructions page: owns its catalog queries and form state. */
import { useState } from 'react';
import { api } from '../api';
import { SettingsPage } from '../SettingsPage';
import type { AgentSettings, Settings } from '../types';
import { HINTS } from './catalog';
import { Card, Field, Toggle } from './controls';
import type { PageProps } from './usePageControls';

type Instructions = Pick<AgentSettings, 'system_prompt' | 'persist_sessions'>;
const fields = ['system_prompt', 'persist_sessions'] as const;

export function InstructionsPage({ settings, setSettings, state, refresh }: PageProps) {
  const saved = { system_prompt: settings.agent.system_prompt, persist_sessions: settings.agent.persist_sessions };
  const [draft, setDraft] = useState<{ original: Instructions; values: Instructions }>();
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const values = draft?.values ?? saved;
  const changed = draft ? fields.filter(key => draft.values[key] !== draft.original[key]) : [];
  const busy = saving || state.queued > 0 || state.status === 'starting';

  function edit(patch: Partial<Instructions>) {
    setDraft(current => ({ original: current?.original ?? saved, values: { ...(current?.values ?? saved), ...patch } }));
    setError('');
    setNotice('');
  }

  async function save() {
    if (!draft || !changed.length || busy) return;
    const changes = Object.fromEntries(changed.map(key => [key, draft.values[key]]));
    const expected = Object.fromEntries(changed.map(key => [key, draft.original[key]]));
    setSaving(true);
    setError('');
    setNotice('');
    try {
      const result = await api<{ settings?: Settings; restarted?: boolean; ok?: boolean; error?: string }>('/api/settings/patch', {
        changes: { agent: changes }, expected: { agent: expected },
      });
      const confirmed = result?.settings;
      if (result?.ok === false || !confirmed?.agent || changed.some(key => confirmed.agent[key] !== draft.values[key])) {
        throw new Error(result?.error || 'Gateway did not confirm the instructions settings.');
      }
      setSettings(confirmed);
      setDraft(undefined);
      setNotice(result.restarted ? 'Instructions saved. The agent is restarting with these settings.' : 'Instructions saved.');
      void refresh().catch(() => undefined);
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : String(failure));
    } finally {
      setSaving(false);
    }
  }

  return (
    <SettingsPage title="Instructions" hint={HINTS.instructions}>
      <div className="page-actions">
        <button type="button" className="primary" disabled={busy || !changed.length} onClick={() => void save()}>
          {saving ? 'Applying…' : 'Save & apply'}
        </button>
      </div>
      {error && <p className="settings-feedback error" role="alert">{error}</p>}
      {notice && <p className="settings-feedback" role="status">{notice}</p>}
      <Card title="Every conversation">
        <Field label="Standing instructions" hint="Added to the start of every conversation">
          <textarea
            rows={5}
            value={values.system_prompt}
            disabled={saving}
            onChange={(e) => edit({ system_prompt: e.target.value })}
          />
        </Field>
        <Toggle
          label="Restore conversation context after restart"
          checked={values.persist_sessions}
          disabled={saving}
          onChange={(b) => edit({ persist_sessions: b })}
        />
      </Card>
    </SettingsPage>
  );
}
