/** helpers page: owns its catalog queries and form state. */
import { SettingsPage } from '../SettingsPage';
import { HINTS } from './catalog';
import { Card, Field, Toggle } from './controls';
import { usePageControls, type PageProps } from './usePageControls';
export function HelpersPage(props: PageProps) {
  const { settings } = props;
  const { agent, saveButton } = usePageControls(props);

  return (
    <SettingsPage title="Helpers" hint={HINTS.helpers}>
      <div className="page-actions">{saveButton}</div>
      <Card title="Delegation">
        <Toggle
          label="Allow the primary agent to delegate read-only work"
          checked={settings.agent.helpers_enabled}
          onChange={(b) => agent({ helpers_enabled: b })}
        />
        <Field label="Maximum helpers">
          <input
            type="number"
            min="1"
            max="4"
            value={settings.agent.helper_workers}
            onChange={(e) =>
              agent({ helper_workers: Number(e.target.value) })
            }
          />
        </Field>
        <Field label="Helper timeout (seconds)">
          <input
            type="number"
            min="1"
            max="600"
            value={settings.agent.helper_timeout_s}
            onChange={(e) =>
              agent({ helper_timeout_s: Number(e.target.value) })
            }
          />
        </Field>
        <p className="dim">
          Helpers return findings to the primary agent. They cannot delegate
          again or control physical devices.
        </p>
      </Card>
    </SettingsPage>
  );
}
