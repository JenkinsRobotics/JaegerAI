import type { PageDef } from '../registry.ts';
import { Demo } from './Demo.tsx';

export const page: PageDef = { id: 'demo', label: 'Pack demo', icon: 'play', section: 'library', order: 12, Page: () => <Demo /> };
