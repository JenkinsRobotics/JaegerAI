import type { PageDef } from '../registry';
import { Settings } from '../Settings';
export const page: PageDef = { id: 'display-settings', label: 'Display settings', icon: 'settings', section: 'tools', order: 90, Page: () => <Settings health={null} /> };
