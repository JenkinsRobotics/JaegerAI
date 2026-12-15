// The sidebar's pure logic, kept apart from AppShell.tsx so it can be tested without a DOM.
import type { ShellItem, ShellSection } from './AppShell.tsx';

/** A count shows only when there is something to count: 0 (or a non-number) renders nothing. */
export function visibleCount(badge: number | string | undefined | null): number | null {
  if (typeof badge !== 'number' || !Number.isFinite(badge) || badge <= 0) return null;
  return badge;
}

/** Caps a count at 99+, as Hermes's Inbox badge does. */
export function countLabel(count: number): string {
  return count > 99 ? '99+' : String(count);
}

/** Case-insensitive substring match on the row's label; an empty query keeps every row. */
export function matchesQuery(label: string, query: string): boolean {
  const needle = query.trim().toLowerCase();
  return needle === '' || label.toLowerCase().includes(needle);
}

/** The rows the search field leaves visible, in their original section order. */
export function filterSections(sections: ShellSection[], query: string): ShellSection[] {
  const trimmed = query.trim();
  if (trimmed === '') return sections;
  return sections
    .map(section => ({ ...section, items: section.items.filter(item => matchesQuery(item.label, trimmed)) }))
    .filter(section => section.items.length > 0);
}

/** True when the search field has a query that no row answers, so the shell can say so. */
export function searchIsEmpty(sections: ShellSection[], query: string): boolean {
  return query.trim() !== '' && filterSections(sections, query).length === 0;
}
