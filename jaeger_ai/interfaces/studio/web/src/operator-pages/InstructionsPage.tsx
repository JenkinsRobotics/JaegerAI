/** instructions page: owns its catalog queries and form state. */
import { SettingsPage } from '../SettingsPage';
import { HINTS } from './catalog';
import { Card, Field, Toggle } from './controls';
import { usePageControls, type PageProps } from './usePageControls';
export function InstructionsPage(props: PageProps) {
  const { settings } = props;
  const { agent, saveButton } = usePageControls(props);

  return (
    <SettingsPage title="Instructions" hint={HINTS.instructions}>
      <div className="page-actions">{saveButton}</div>
      <Card title="Every conversation">
        <Field label="Standing instructions" hint="Added to the start of every conversation">
          <textarea
            rows={5}
            value={settings.agent.system_prompt}
            onChange={(e) => agent({ system_prompt: e.target.value })}
          />
        </Field>
        <Toggle
          label="Restore conversation context after restart"
          checked={settings.agent.persist_sessions}
          onChange={(b) => agent({ persist_sessions: b })}
        />
      </Card>
    </SettingsPage>
  );
}
