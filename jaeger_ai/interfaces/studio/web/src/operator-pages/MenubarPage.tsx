/** menubar page: owns its catalog queries and form state. */
import { api } from "../api";
import { IdentityPicker } from "../Identity";
import { SettingsPage } from "../SettingsPage";
import { HINTS } from "./catalog";
import { Card, Field } from "./controls";
import { type PageProps } from "./usePageControls";
import { MenuPreview, NativeMenuStatus } from "../settings/MenuPreview";
import { openFloating } from "../desktopBridge";
export function MenubarPage(props: PageProps) {
  const { settings, setSettings, act } = props;

  return (
    <SettingsPage title="Menu bar" hint={HINTS.menubar}>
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
      <Card title="Menu bar">
        <Field label="Menu icon" hint="The icon in the macOS menu bar">
          <IdentityPicker
            slot="menu"
            value={settings.appearance.menu_icon}
            onChange={(menu_icon) =>
              setSettings({
                ...settings,
                appearance: { ...settings.appearance, menu_icon },
              })
            }
          />
        </Field>
        <Field label="Left-click menu" hint="What a click on that icon opens">
          <select
            value={settings.appearance.menu_style}
            onChange={(e) =>
              setSettings({
                ...settings,
                appearance: {
                  ...settings.appearance,
                  menu_style: e.target.value as
                    "classic" | "control_center" | "compact",
                },
              })
            }
          >
            <option value="control_center">Nexus control center</option>
            <option value="classic">Classic menu</option>
            <option value="compact">Lilith compact</option>
          </select>
        </Field>
        <p>
          The icon and menu layout are independent. Current avatar uses the same
          video output as your selected pack, with the original icon while it
          loads. Right-click always opens the classic menu. Quick Ask, task
          status, model, device and Stop use this robot’s primary agent.
        </p>
        <NativeMenuStatus />
        <p>
          Lilith compact shows the agent portrait, live status and quick
          actions. Floating Input opens a separate input bar; Quick Ask keeps
          its full conversation window.
        </p>
        <button onClick={() => void openFloating()}>Open Floating Input</button>
      </Card>
      <Card title="Preview">
        <MenuPreview appearance={settings.appearance} state={props.state} />
      </Card>
    </SettingsPage>
  );
}
