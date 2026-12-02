import type { PageDef } from '../registry.ts';
import { Perform } from './Perform.tsx';

export const page: PageDef = { id: 'perform', label: 'Perform', icon: 'play', section: 'workspace', order: 20, Page: Perform };
