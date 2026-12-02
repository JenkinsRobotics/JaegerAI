/** voice page: owns its catalog queries and form state. */
import { useState } from 'react';
import { SettingsPage } from '../SettingsPage';
import type { Device } from '../types';
import { HINTS, TITLES } from './catalog';
import { Card, Field, Toggle } from './controls';
import { usePageControls, usePageQuery, type PageProps } from './usePageControls';
export function VoicePage(props: PageProps) {
  const { settings, setError } = props;
  const { voice, saveButton } = usePageControls(props);
  const [device, setDevice] = useState<Device | null>(null);
  usePageQuery('/api/device', setDevice, setError, 30000);
  return (
    <SettingsPage title={TITLES.voice} hint={HINTS.voice}>
      <div className="page-actions">{saveButton}</div>
      <Card title="Speech on this robot">
        <Toggle
          label="Enable the existing speech and hearing pipeline"
          checked={settings.voice.enabled}
          onChange={(b) => voice({ enabled: b })}
        />
        <Toggle
          label="Listen on the selected microphone"
          checked={settings.voice.microphone_enabled}
          onChange={(b) => voice({ microphone_enabled: b })}
        />
        <div className="form-grid">
          <Field label="Kokoro voice">
            <input
              value={settings.voice.voice}
              onChange={(e) => voice({ voice: e.target.value })}
            />
          </Field>
          <Field label="Whisper model">
            <input
              value={settings.voice.hearing}
              onChange={(e) => voice({ hearing: e.target.value })}
            />
          </Field>
          <Field label="Speaker">
            <select
              value={settings.voice.output_device ?? ""}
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
              value={settings.voice.input_device ?? ""}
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
