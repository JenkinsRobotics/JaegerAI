import type { LucideIcon } from 'lucide-react';

export type RailEntry = {
  id: string;
  label: string;
  icon: LucideIcon;
  current?: boolean;
  disabled?: boolean;
  select: () => void;
};

export function RailGroup({ title, entries }: { title: string; entries: RailEntry[] }) {
  if (!entries.length) return null;
  return <section aria-label={title || undefined}>
    {title && <h2>{title}</h2>}
    {entries.map(({ id, label, icon: Icon, current, disabled, select }) =>
      <button key={id} type="button" onClick={select} disabled={disabled}
        aria-current={current ? 'page' : undefined}>
        <Icon size={16} strokeWidth={1.7} aria-hidden="true" />
        <span>{label}</span>
      </button>)}
  </section>;
}
