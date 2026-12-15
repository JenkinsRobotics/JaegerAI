// The shortcut help sheet: a small list of the chat's keyboard shortcuts.
import { platformFor, shortcutList } from './shortcuts.ts';

export function ShortcutHelp({ open, onClose }: { open: boolean; onClose: () => void }) {
  if (!open) return null;
  const os = platformFor(typeof navigator === 'undefined' ? undefined : navigator.userAgent, typeof navigator === 'undefined' ? undefined : navigator.platform);
  return (
    <div className="nx-chat-help" role="dialog" aria-label="Keyboard shortcuts">
      <div className="nx-chat-help-head">
        <span>Keyboard shortcuts</span>
        <button type="button" className="nx-chat-icon-button" aria-label="Close help" onClick={onClose}>×</button>
      </div>
      <dl className="nx-chat-help-list">
        {shortcutList(os).map((s) => (
          <div key={s.shortcut} className="nx-chat-help-row">
            <dt><kbd>{s.keys}</kbd></dt>
            <dd>{s.label}</dd>
          </div>
        ))}
        <div className="nx-chat-help-row">
          <dt><kbd>Enter</kbd></dt><dd>Send the message</dd>
        </div>
        <div className="nx-chat-help-row">
          <dt><kbd>Shift + Enter</kbd></dt><dd>Add a line</dd>
        </div>
      </dl>
    </div>
  );
}
