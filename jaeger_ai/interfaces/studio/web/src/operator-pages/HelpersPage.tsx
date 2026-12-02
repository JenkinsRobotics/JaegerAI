/** helpers page: owns its catalog queries and form state. */
import { SettingsPage } from "../SettingsPage";
import { HINTS } from "./catalog";
import { Card, Field, Toggle } from "./controls";
import { usePageControls, type PageProps } from "./usePageControls";
export function HelpersPage(props: PageProps) {
  const { settings } = props;
  const { agent, saveButton } = usePageControls(props);

  return (
    <SettingsPage title="Helpers" hint={HINTS.helpers}>
      <div className="page-actions">{saveButton}</div>
      <Card title="Delegation">
        <Toggle
          label="Review background helper results automatically"
          checked={settings.agent.helper_auto_followup !== false}
          onChange={(helper_auto_followup) => agent({ helper_auto_followup })}
        />
        <p className="dim">
          Queue one bounded parent review after background helpers finish. Stop
          agent work pauses this option. Cancelled, remote and recursive tasks
          require manual review.
        </p>
        <Toggle
          label="Allow the primary agent to delegate work"
          checked={settings.agent.helpers_enabled}
          onChange={(b) => agent({ helpers_enabled: b })}
        />
        <Toggle
          label="Allow isolated worker files"
          checked={!!settings.agent.helper_workspace_writes}
          onChange={(helper_workspace_writes) =>
            agent({ helper_workspace_writes })
          }
        />
        <p className="dim">
          Build helpers can create and edit private copies of selected workspace
          files. Review their deliverables before publishing. They cannot
          execute host commands. Python/JSON checks validate syntax only.
        </p>
        <Field label="Maximum helpers">
          <input
            type="number"
            min="1"
            max="4"
            value={settings.agent.helper_workers}
            onChange={(e) => agent({ helper_workers: Number(e.target.value) })}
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
