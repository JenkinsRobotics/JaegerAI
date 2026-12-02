// A toolbar button that opens a short menu of choices, the chosen one ticked (the library's Sort and view menus).
import { useState } from 'react';
import { Icon } from '../../../app-shell/AppShell';

export function BarMenu<T extends string>({ label, icon, text, value, options, onChoose }: { label: string; icon: string; text?: string; value: T; options: { id: T; label: string; icon?: string }[]; onChoose: (id: T) => void }) {
  const [open, setOpen] = useState(false);
  return (
    <span className="bar-menu" onBlur={e => { if (!e.currentTarget.contains(e.relatedTarget)) setOpen(false); }} onKeyDown={e => { if (e.key === 'Escape') setOpen(false); }}>
      <button className="bar-button" aria-label={label} aria-haspopup="menu" aria-expanded={open} onClick={() => setOpen(!open)}>
        <Icon name={icon} />{text ? <span>{text}</span> : null}<Icon name="chevron-right" />
      </button>
      {open ? <span className="bar-pop" role="menu">{options.map(o => (
        <button key={o.id} role="menuitemradio" aria-checked={o.id === value} onClick={() => { onChoose(o.id); setOpen(false); }}>
          <i aria-hidden="true">{o.id === value ? '✓' : ''}</i>{o.icon ? <Icon name={o.icon} /> : null}{o.label}
        </button>))}</span> : null}
    </span>
  );
}
