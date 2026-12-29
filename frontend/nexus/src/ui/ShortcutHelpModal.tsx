// Discoverable Keyboard Shortcuts help overlay (toggled with '?').

import { useEffect, useRef } from 'react';
import { Keyboard, X } from 'lucide-react';
import { SHORTCUT_HELP_ENTRIES, type ShortcutEntry } from './keyboardShortcuts.ts';
import './shortcut-help.css';

export interface ShortcutHelpModalProps {
  open: boolean;
  onClose: () => void;
}

const GROUPS: readonly ShortcutEntry['group'][] = ['Workspace', 'Navigation', 'Review'];

export function ShortcutHelpModal({ open, onClose }: ShortcutHelpModalProps) {
  const closeBtnRef = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    if (open) closeBtnRef.current?.focus();
  }, [open]);

  if (!open) return null;

  return (
    <div
      className="jg-shortcut-backdrop"
      role="dialog"
      aria-modal="true"
      aria-labelledby="jg-shortcut-help-title"
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div className="jg-shortcut-modal">
        <div className="jg-shortcut-head">
          <div className="jg-shortcut-title-wrap">
            <Keyboard size={16} aria-hidden="true" />
            <h2 id="jg-shortcut-help-title">Keyboard shortcuts</h2>
          </div>
          <button
            ref={closeBtnRef}
            type="button"
            className="jg-shortcut-close"
            aria-label="Close keyboard shortcuts"
            onClick={onClose}
          >
            <X size={16} aria-hidden="true" />
          </button>
        </div>

        <div className="jg-shortcut-groups">
          {GROUPS.map((group) => {
            const items = SHORTCUT_HELP_ENTRIES.filter((entry) => entry.group === group);
            return (
              <section key={group} className="jg-shortcut-group" aria-label={group}>
                <h3>{group}</h3>
                <ul className="jg-shortcut-list">
                  {items.map((item) => (
                    <li key={item.id} className="jg-shortcut-row">
                      <span>{item.label}</span>
                      <kbd className="jg-shortcut-kbd">{item.keys}</kbd>
                    </li>
                  ))}
                </ul>
              </section>
            );
          })}
        </div>

        <p className="jg-shortcut-foot">
          Press <kbd className="jg-shortcut-kbd">?</kbd> anytime outside text fields, or{' '}
          <kbd className="jg-shortcut-kbd">Esc</kbd> to dismiss.
        </p>
      </div>
    </div>
  );
}
