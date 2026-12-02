// The app's pages. A folder here with a page.tsx is a page in the navigation: nothing else is edited to add one.
//
//   pages/<id>/page.tsx   export const page: PageDef = { id, label, icon, section, order, Page };
//
// `icon` is a name from app-shell/icons.js. `section` is where it sits in the navigation; `order` sorts within it.
// `Page` gets `go(id)` to open another page. Home and Settings are the shell's own and are not listed here.
import type { ComponentType } from 'react';

export type Section = 'workspace' | 'library' | 'tools';
export type PageDef = { id: string; label: string; icon: string; section: Section; order: number; Page: ComponentType<{ go: (id: string) => void }> };
export const SECTIONS: { id: Section; title: string }[] = [{ id: 'workspace', title: 'Workspace' }, { id: 'library', title: 'Library' }, { id: 'tools', title: 'Tools' }];

const found = import.meta.glob<{ page: PageDef }>('./*/page.tsx', { eager: true });
export const PAGES: PageDef[] = Object.values(found).map(m => m.page).sort((a, b) => a.order - b.order || a.label.localeCompare(b.label));
