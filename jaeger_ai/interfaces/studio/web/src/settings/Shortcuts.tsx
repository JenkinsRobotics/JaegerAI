import { SettingsPage } from "../SettingsPage";
import { COMMANDS } from "../commands/catalog";
import { openFloating } from "../desktopBridge";
export function Shortcuts() {
  return (
    <SettingsPage
      title="Keyboard & windows"
      hint="The same conversations and primary agent in every window."
    >
      <section className="settings-section">
        {[
          ["New chat", "⌘ / Ctrl + Shift + N"],
          ["Open settings", "⌘ / Ctrl + ,"],
          ["Send a message", "Enter or ⌘ / Ctrl + Enter"],
          ["New line", "Shift + Enter"],
          ["Chat commands", "/ · ↑ / ↓ · Tab to complete · Enter to run"],
          ["Recall recent inputs", "Alt + ↑ / ↓"],
          [
            "Floating Input",
            "Configure its global shortcut in Mac app settings",
          ],
          ["Close a menu", "Escape"],
          ["Move between chat tabs", "← / →, Home, End"],
          ["Resize focused pane divider", "← / →"],
        ].map(([label, key]) => (
          <div className="setting-row" key={label}>
            <b>{label}</b>
            <kbd>{key}</kbd>
          </div>
        ))}
      </section>
      <section className="settings-section">
        <h2>Chat commands</h2>
        <p>
          Commands run locally in main chat, Quick Ask, Floating Input and Rich
          TUI. Start with // to send a literal slash to the agent. Clear only
          hides earlier messages in this window; it does not clear model
          context.
        </p>
        {COMMANDS.map((c) => (
          <div className="setting-row" key={c.name}>
            <code>
              /{c.name} {c.args}
            </code>
            <span>{c.hint}</span>
          </div>
        ))}
      </section>
      <section className="settings-section">
        <h2>Windows</h2>
        <p>
          Quick Ask is a compact conversation window. Rich TUI keeps the
          original terminal presentation and shares the same commands. Input
          recall is kept only in the current window. /busy queue or /busy steer
          changes what Send does while working.
        </p>
        <div className="settings-buttons">
          <button onClick={() => void openFloating()}>
            Open Floating Input
          </button>
          <a href="/?surface=quick" target="_blank" rel="noreferrer">
            Open Quick Ask ↗
          </a>
          <a href="/?surface=tui" target="_blank" rel="noreferrer">
            Open Rich TUI ↗
          </a>
        </div>
      </section>
    </SettingsPage>
  );
}
