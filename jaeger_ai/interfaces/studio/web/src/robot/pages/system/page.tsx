import type { PageDef } from '../registry.ts';
import { System } from './System.tsx';

export const page: PageDef = { id: 'system', label: 'System', icon: 'gauge', section: 'tools', order: 20, Page: System };
