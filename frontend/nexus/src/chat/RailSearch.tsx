import { Search, X } from 'lucide-react';

export function RailSearchButton({ label, expanded, toggle }: {
  label: string; expanded: boolean; toggle: () => void;
}) {
  return <button type="button" className="nx-rail-icon-button" aria-label={label}
    aria-expanded={expanded} onClick={toggle}><Search size={15} aria-hidden="true" /></button>;
}

export function RailSearch({ label, value, change, close }: {
  label: string; value: string; change: (query: string) => void; close: () => void;
}) {
  return <label className="nx-rail-search" onKeyDown={event => {
    if (event.key === 'Escape') { event.preventDefault(); event.stopPropagation(); close(); }
  }}>
    <Search size={13} aria-hidden="true" />
    <input type="search" value={value} placeholder={label + '…'} aria-label={label}
      autoFocus onChange={event => change(event.target.value)} />
    <button type="button" className="nx-rail-icon-button" aria-label="Close search" onClick={close}>
      <X size={14} aria-hidden="true" />
    </button>
  </label>;
}
