/** settings page: owns its catalog queries and form state. */
import { SettingsPage as SettingsFrame } from '../SettingsPage';
import { HINTS } from './catalog';
import { Card, Field } from './controls';
import { usePageControls, type PageProps } from './usePageControls';
import { AgentIconSettings } from './AgentIconSettings';
export function IdentityPage(props: PageProps) {
  const { settings, setSettings } = props;
  const { saveButton } = usePageControls(props);

  return (
    <SettingsFrame title="Identity" hint={HINTS.settings}>
      <div className="page-actions">{saveButton}</div>
      <Card title="This robot">
        <Field label="Robot name" hint="What the agent calls itself and what the app shows">
          <input
            value={settings.robot_name}
            onChange={(e) =>
              setSettings({ ...settings, robot_name: e.target.value })
            }
          />
        </Field>
        <Field label="Profile" hint="The kind of robot this agent runs on">
          <select
            value={settings.robot_profile}
            onChange={(e) =>
              setSettings({ ...settings, robot_profile: e.target.value })
            }
          >
            {["generic", "mochi", "jp01"].map((p) => (
              <option key={p}>{p}</option>
            ))}
          </select>
        </Field>
      </Card>
      <AgentIconSettings {...props} />
    </SettingsFrame>
  );
}
