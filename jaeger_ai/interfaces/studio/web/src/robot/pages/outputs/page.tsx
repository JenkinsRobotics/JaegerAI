import type { PageDef } from '../registry.ts';
import { Outputs } from './Outputs.tsx';

export const page: PageDef = { id: 'outputs', label: 'Outputs', icon: 'display', section: 'workspace', order: 10, Page: ({ go }) => <Outputs go={go} /> };
