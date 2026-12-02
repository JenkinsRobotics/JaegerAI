import type { PageDef } from '../registry.ts';
import { Assets } from './Assets.tsx';

export const page: PageDef = { id: 'assets', label: 'Assets', icon: 'folder', section: 'library', order: 20, Page: Assets };
