import type { PageDef } from '../registry.ts';
import { Library } from './Library.tsx';

export const page: PageDef = { id: 'avatars', label: 'Avatar library', icon: 'library', section: 'library', order: 10, Page: ({ go }) => <Library onOpened={() => go('demo')} onCharacter={() => go('character')} /> };
