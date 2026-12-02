import type { PageDef } from '../registry.ts';
import { Editors } from './Editors.tsx';

export const page: PageDef = { id: 'editors', label: 'Editors', icon: 'tools', section: 'tools', order: 10, Page: Editors };
