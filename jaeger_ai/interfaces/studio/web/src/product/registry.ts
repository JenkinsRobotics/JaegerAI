/** JaegerAI additions. Every Agent 1.6.1 route remains in the base navigation. */
import {MAIN_CHAT_SESSION_ID} from './sessionIds';

export const productPages = {
  'ai-office': {title: 'Live Office', path: '/experience/?view=office'},
  'ai-assignments': {title: 'Assignments & autonomy', path: '/experience/?view=assignments'},
  'ai-logs': {title: 'Agent logs', path: '/experience/?view=logs'},
  'ai-roster': {title: 'Team & budgets', path: '/office'},
  'ai-agents': {title: 'Default agents & characters', path: '/characters'},
  'ai-work': {title: 'Projects & workflows', path: '/tasks'},
  'ai-goals': {title: 'Persistent goals', path: '/goals'},
  'ai-research': {title: 'Deep research', path: '/research-legacy'},
  'ai-feed': {title: 'Feed', path: '/feed'},
  'ai-creator': {title: 'Creator', path: '/creator'},
  'ai-youtube': {title: 'YouTube', path: '/youtube-legacy'},
  'ai-studio': {title: 'Media studio', path: '/studio-legacy'},
  'ai-media': {title: 'Media & outputs', path: '/library-legacy'},
  'ai-memory': {title: 'Knowledge & learning', path: '/memory'},
  'ai-models': {title: 'Models & JEV routing', path: '/models'},
  'ai-tools': {title: 'Gateway tools', path: '/tools'},
  'ai-skills': {title: 'Gateway skills', path: '/skills'},
  'ai-integrations': {title: 'Gateway connections', path: '/integrations'},
  'ai-droid': {title: 'Droid & live vision', path: '/droid'},
  'ai-live': {title: 'Live voice & displays', path: '/experience/'},
  'ai-chat': {title: 'Gateway conversation & voice', path: '/'},
  'ai-settings': {title: 'JaegerAI settings', path: '/settings'},
} as const;
export type ProductPageId = keyof typeof productPages;
export type NativeRouteKind = 'office' | 'assignments' | 'logs' | 'live' | 'workspace' | 'chat';
export type NativeProductRoute = {
  id: ProductPageId;
  title: string;
  path: string;
  kind: NativeRouteKind;
};

export const productTitles: Record<string,string> = Object.fromEntries(Object.entries(productPages).map(([id,page])=>[id,page.title]));
// Separate route IDs keep shared controls inside the selected Settings section.
for (const id of ['ai-settings','ai-models','ai-integrations'] as const) productTitles[id+'-settings'] = productPages[id].title;

export function canonicalProductPageId(id: string): ProductPageId | undefined {
  const key = id in productPages ? id : id.replace(/-settings$/, '');
  return key in productPages ? (key as ProductPageId) : undefined;
}

export function productPage(id: string) {
  const key = canonicalProductPageId(id);
  return key ? productPages[key] : undefined!;
}

export function nativeProductRoute(id: string): NativeProductRoute | undefined {
  const canonical = canonicalProductPageId(id);
  if (!canonical) return undefined;
  const page = productPages[canonical];
  const kind: NativeRouteKind =
    canonical === 'ai-office' ? 'office'
    : canonical === 'ai-assignments' ? 'assignments'
    : canonical === 'ai-logs' ? 'logs'
    : canonical === 'ai-live' ? 'live'
    : canonical === 'ai-chat' ? 'chat'
    : 'workspace';
  return { id: canonical, title: page.title, path: page.path, kind };
}

/** Engine-owned screens use JaegerAI's authoritative controls under the same shell. */
export const enginePages: Record<string, ProductPageId> = {
  models: 'ai-models',
  skills: 'ai-skills',
  helpers: 'ai-assignments',
};

export function productURL(page: string, theme: string) {
  const feature = productPage(page);
  const url = new URL(feature.path.startsWith('/experience/') ? feature.path : '/ai' + feature.path, location.origin);
  url.searchParams.set('nexus', '1');
  url.searchParams.set('foundation', '1');
  url.searchParams.set('theme', theme);
  if (url.searchParams.get('view') === 'assignments') url.searchParams.set('job_session', MAIN_CHAT_SESSION_ID);
  return url.pathname + url.search;
}
