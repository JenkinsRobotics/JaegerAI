import { useState, type KeyboardEvent } from 'react';
import type { TabProps } from './shared';
import { platformFor, shortcutList } from '../chat/shortcuts.ts';

type Binding = { id: string; label: string; keys: string[]; fixed?: boolean };

function groups(): Record<string, Binding[]> {
  const os = typeof navigator === 'undefined' ? 'other' : platformFor(navigator.userAgent, navigator.platform);
  const mac = os === 'mac';
  return {
    Chat: shortcutList(os).map(({shortcut, label, keys}) => ({
      id: shortcut,
      label: shortcut === 'toggle-help' ? 'Show or hide shortcut help' : label,
      keys: shortcut === 'new-chat' && mac ? [keys, '⌃⌘N'] : [keys],
      fixed: shortcut === 'stop',
    })),
    Composer: [
      {id:'send', label:'Send or queue a message', keys:['Enter'], fixed:true},
      {id:'newline', label:'Insert a line break', keys:['Shift+Enter'], fixed:true},
    ],
    Workspace: [
      {id:'layouts', label:'Toggle layout editor', keys:[mac ? '⇧⌘\\' : 'Ctrl+Shift+\\']},
      {id:'customize', label:'Customize the focused status bar', keys:['Shift+F10'], fixed:true},
    ],
    'Command palette': [
      {id:'navigate', label:'Move between results', keys:['↑', '↓'], fixed:true},
      {id:'choose', label:'Open selected result', keys:['Enter'], fixed:true},
      {id:'close', label:'Close the palette', keys:['Esc'], fixed:true},
    ],
  };
}

export default function Page({gateway, open: _open}: TabProps) {
  const [query, search] = useState('');
  const [expanded, expand] = useState(false);
  const [folded, fold] = useState<Record<string, boolean>>({});
  const [capture, record] = useState('');
  const [pending, wait] = useState(false);
  const [notice, report] = useState('');
  const needle = query.trim().toLowerCase();
  const categories = groups();
  const all = Object.values(categories).flat();
  const visible = Object.entries(categories).map(([name, rows]) => ({name, rows: rows.filter(row =>
    [row.label, row.id, name, ...row.keys].some(value => value.toLowerCase().includes(needle))
  )})).filter(group => group.rows.length);

  async function change(action: 'rebind' | 'clear' | 'reset-all', input?: Record<string, unknown>) {
    record('');
    if (pending) return;
    const settings = (gateway as TabProps['gateway'] & {
      settings?: {action(tab: string, action: string, input?: Record<string, unknown>): Promise<Record<string, unknown>>};
    })?.settings;
    if (!settings?.action) {
      report('Shortcut editing is unavailable in this client.');
      return;
    }
    wait(true);
    report('Checking shortcut support…');
    try {
      const result = await settings.action('keybinds', action, input);
      // The running Nexus listeners are fixed. Never present a requested chord as active.
      report(result?.ok === true && result.applied === true
        ? 'The gateway confirmed the change. This view shows the built-in shortcuts.'
        : 'Shortcut editing is unavailable. Showing built-in shortcuts.');
    } catch {
      report('Could not confirm the change. Showing built-in shortcuts.');
    } finally {
      wait(false);
    }
  }

  function keydown(event: KeyboardEvent<HTMLButtonElement>, id: string) {
    if (capture !== id || event.key === 'Tab') return;
    event.preventDefault();
    event.stopPropagation();
    if (event.key === 'Escape') { record(''); report(''); return; }
    if (event.repeat || event.nativeEvent.isComposing || /^(Shift|Control|Alt|Meta|Dead|Process|Unidentified)$/.test(event.key)) return;
    const key = event.key === ' ' ? 'Space' : event.key.length === 1 ? event.key.toUpperCase() : event.key;
    const combo = [event.ctrlKey && 'Ctrl', event.altKey && 'Alt', event.shiftKey && 'Shift', event.metaKey && 'Meta', key].filter(Boolean).join('+');
    const conflict = all.find(row => row.id !== id && row.keys.some(keys =>
      keys.replace('⌃','Ctrl+').replace('⇧','Shift+').replace('⌘','Meta+') === combo));
    if (conflict) {
      report(`Already used by “${conflict.label}”. Try another shortcut or press Esc to cancel.`);
      return;
    }
    void change('rebind', {id, combo});
  }

  return <section>
    <h2>Keyboard shortcuts</h2>
    <p>Browse built-in shortcuts. Select a key to request a change, or press Esc to cancel. Chat shortcuts work in the chat pane.</p>
    <input type="search" aria-label="Search shortcuts" placeholder="Search shortcuts" value={query}
      onChange={event => search(event.target.value)} />
    <p role="status">{notice}</p>
    {!visible.length ? <p>No shortcuts found for “{query.trim()}”.</p> : <div className="ns-card">
      <div className="ns-line">
        <div><strong>All shortcuts</strong><p>{all.length} built-in shortcuts</p></div>
        <button type="button" aria-expanded={!!needle || expanded} disabled={!!needle}
          onClick={() => expand(!expanded)}>{needle || expanded ? 'Hide' : 'Show'}</button>
      </div>
      {(needle || expanded) && visible.map(({name, rows}) => {
        const shown = !!needle || !folded[name];
        return <section key={name}>
          <div className="ns-line"><button type="button" aria-expanded={shown} disabled={!!needle}
            onClick={() => fold({...folded, [name]: shown})}>{shown ? '▾' : '▸'} {name}</button></div>
          {shown && rows.map(({id, label, keys, fixed}) => {
            const caps = <kbd>{keys.join(' / ')}</kbd>;
            return <div className="ns-line" key={id}>
              <div><strong>{label}</strong></div>
              {fixed ? caps : <div>
                <button type="button" disabled={pending} aria-label={`Rebind ${label}`} aria-pressed={capture === id}
                  onClick={event => {event.currentTarget.focus(); report(''); record(capture === id ? '' : id);}}
                  onBlur={() => {if (capture === id) {record(''); report('');}}}
                  onKeyDown={event => keydown(event, id)}>{capture === id ? 'Press a shortcut…' : caps}</button>{' '}
                <button type="button" disabled={pending} aria-label={`Clear ${label}`}
                  onClick={() => void change('clear', {id})}>Clear</button>
              </div>}
            </div>;
          })}
        </section>;
      })}
    </div>}
    <button type="button" disabled={pending} onClick={() => void change('reset-all')}>Reset all shortcuts</button>
  </section>;
}
