/** appearance page: owns its catalog queries and form state. */
import { api } from '../api';
import { IdentityPicker } from '../Identity';
import { SettingsPage } from '../SettingsPage';
import { HINTS } from './catalog';
import { MARK, Card } from './controls';
import { type PageProps } from './usePageControls';


export function AppearancePage(props: PageProps) {
  const { settings, setSettings, act } = props;

  return (
    <SettingsPage title="App icon" hint={HINTS.appearance}>
      <div className="toolbar">
        <button
          onClick={() =>
            act(async () => {
              await api("/api/appearance", settings.appearance);
            }, "Appearance saved. The desktop icon and menu update automatically.")
          }
        >
          Save appearance
        </button>
      </div>
      <Card title="App icon">
        <p>
          Choose the Dock and app header icon. Both original designs and the current avatar are available.
        </p>
        <IdentityPicker slot="app" value={settings.appearance.app_icon} onChange={app_icon => setSettings({ ...settings, appearance: { ...settings.appearance, app_icon } })} />
        <div className="original-mark">
          {MARK}
          <span>Previous Agent web mark, preserved for comparison.</span>
        </div>
      </Card>
    </SettingsPage>
  );
}
