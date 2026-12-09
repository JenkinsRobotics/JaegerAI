/** voice page: owns its catalog queries and form state. */
import { useRef, useState } from 'react';
import { api } from '../api';
import { SettingsPage } from '../SettingsPage';
import type { Device, Settings } from '../types';
import { HINTS, TITLES } from './catalog';
import { Card, Field, Toggle } from './controls';
import { usePageQuery, type PageProps } from './usePageControls';

type Voice = Settings['voice'];
const voiceFields = ['enabled', 'microphone_enabled', 'voice', 'hearing', 'output_device', 'input_device'] as const;

export function VoicePage(props: PageProps) {
  const { settings, setSettings, state, act, setError } = props;
  const [draft, setDraft] = useState<{ original: Voice; values: Partial<Voice> }>();
  const [saving, setSaving] = useState(false);
  const pending = useRef(false);
  const [device, setDevice] = useState<Device | null>(null);
  usePageQuery('/api/device', setDevice, setError, 30000);
  const current = { ...settings.voice, ...draft?.values };
  const changed = voiceFields.filter(key => draft?.values[key] !== undefined && draft.values[key] !== draft.original[key]);
  const voice = (patch: Partial<Voice>) => {
    setDraft(previous => ({
      original: previous?.original ?? settings.voice,
      values: { ...previous?.values, ...patch },
    }));
  };
  const disabled = saving || state.queued > 0 || state.status === 'starting';
  const save = async () => {
    if (pending.current || disabled || !draft || changed.length === 0) return;
    pending.current = true;
    setSaving(true);
    try {
      await act(async () => {
        const changes = Object.fromEntries(changed.map(key => [key, draft.values[key]]));
        const expected = Object.fromEntries(changed.map(key => [key, draft.original[key]]));
        const result = await api<{ settings: Settings }>('/api/settings/patch', {
          changes: { voice: changes }, expected: { voice: expected },
        });
        setSettings(result.settings);
        setDraft(undefined);
      }, 'Voice settings saved.');
    } finally {
      pending.current = false;
      setSaving(false);
    }
  };
  return (
    <SettingsPage title={TITLES.voice} hint={HINTS.voice}>
      <div className="page-actions">
        <button className="primary" type="button" disabled={disabled || changed.length === 0} onClick={() => void save()}>
          {saving ? 'Applying…' : 'Save & apply'}
        </button>
      </div>
      <Card title="Speech on this robot">
        <Toggle
          label="Enable the existing speech and hearing pipeline"
          checked={current.enabled}
          disabled={saving}
          onChange={(b) => voice({ enabled: b })}
        />
        <Toggle
          label="Listen on the selected microphone"
          checked={current.microphone_enabled}
          disabled={saving}
          onChange={(b) => voice({ microphone_enabled: b })}
        />
        <div className="form-grid">
          <Field label="Kokoro voice">
            <input
              value={current.voice}
              disabled={saving}
              onChange={(e) => voice({ voice: e.target.value })}
            />
          </Field>
          <Field label="Whisper model">
            <input
              value={current.hearing}
              disabled={saving}
              onChange={(e) => voice({ hearing: e.target.value })}
            />
          </Field>
          <Field label="Speaker">
            <select
              value={current.output_device ?? ""}
              disabled={saving}
              onChange={(e) =>
                voice({
                  output_device:
                    e.target.value === "" ? null : Number(e.target.value),
                })
              }
            >
              <option value="">System default</option>
              {device?.audio_devices
                .filter((d) => d.outputs > 0)
                .map((d) => (
                  <option key={d.id} value={d.id}>
                    {d.name}
                  </option>
                ))}
            </select>
          </Field>
          <Field label="Microphone">
            <select
              value={current.input_device ?? ""}
              disabled={saving}
              onChange={(e) =>
                voice({
                  input_device:
                    e.target.value === "" ? null : Number(e.target.value),
                })
              }
            >
              <option value="">System default</option>
              {device?.audio_devices
                .filter((d) => d.inputs > 0)
                .map((d) => (
                  <option key={d.id} value={d.id}>
                    {d.name}
                  </option>
                ))}
            </select>
          </Field>
        </div>
        <p className="dim">
          Voice replies play on the robot’s speaker. Audio modules and their
          models must be installed on that device.
        </p>
      </Card>
    </SettingsPage>
  );
}
