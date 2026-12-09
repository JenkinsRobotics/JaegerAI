/** JaegerAI additions. Every Agent 1.6.1 route remains in the base navigation. */
import type {ShellSection} from '../app-shell/AppShell';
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
const item = (id: ProductPageId, icon: string, group?: string) => ({id,label:productPages[id].title,icon,group});

export function extendSections(base: ShellSection[]): ShellSection[] {
  const sections = base.map(section => ({...section, items:[...section.items]}));
  const add = (section: string, items: ShellSection["items"]) => sections.find(s=>s.id===section)?.items.push(...items);
  add('space', [item('ai-work','workflow','JaegerAI'),item('ai-goals','tasks','JaegerAI'),item('ai-research','sparkles','JaegerAI'),item('ai-memory','brain','JaegerAI')]);
  add('customize',[item('ai-integrations','plug','JaegerAI Gateway'),item('ai-tools','wrench','JaegerAI Gateway'),item('ai-skills','sparkles','JaegerAI Gateway')]);
  add('robot',[item('ai-droid','hardware'),item('ai-live','mic','Live stage & voice')]);
  add('settings',[item('ai-settings','settings','JaegerAI'),item('ai-models','hardware','JaegerAI'),item('ai-integrations','plug','JaegerAI')].map(row=>({...row,id:row.id+'-settings'})));
  sections.splice(2,0,{id:'office',title:'Office',icon:'workflow',items:[item('ai-office','workflow'),item('ai-assignments','tasks'),item('ai-logs','history'),item('ai-roster','brain'),item('ai-agents','character')]});
  const at = sections.findIndex(s=>s.id==='animatronics');
  sections.splice(at,0,{id:'studio',title:'Studio',icon:'film',divider:true,items:[item('ai-feed','history'),item('ai-creator','film'),item('ai-youtube','play'),item('ai-studio','edit'),item('ai-media','folder')]});
  return sections;
}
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
  helpers: 'ai-assignments', subagents: 'ai-office',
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
