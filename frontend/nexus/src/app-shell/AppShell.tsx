import {SearchPalette} from './SearchPalette.tsx';
import { FooterIcon } from '../status/FooterIcon.tsx';
import { Menu } from 'lucide-react';
// NexusUI app shell for React apps: the standard container and navigation bar (app-shell.css says where it comes from).
// Copy this folder into the app (AppShell.tsx, app-shell.css, icons.js); the app owns its copy. app-shell.js is the
// same shell for apps without React.
//
//   <AppShell id="jaeger-ai" brand={{ name: 'Jaeger', suffix: 'AI', mark: '/mark.svg' }}
//     sections={[{ id: 'workspace', title: 'Workspace', items: [{ id: 'chat', label: 'Chat', icon: 'comment' }] }]}
//     current={page} onSelect={setPage} settings={{ id: 'settings', label: 'Settings', icon: 'settings' }}
//     profile={{ name: 'Jaeger', detail: 'Gateway · qwen3', connection: 'connected' }}
//     status={{ name: 'Jaeger AI', connection: 'connected', message: '', company: 'Jenkins Robotics' }}>
//     {the app's page, unchanged}
//   </AppShell>
//
// The sidebar follows the Hermes interface's sidebar (sidebar.css carries its measurements): a brand row with the
// product mark, its name and a Search button that opens a field filtering the rows; the main list; a separated
// "Jaeger" entry under a top border; then Notifications (with a count) and Settings; the account row at the very bottom.
import { useEffect, useState, useSyncExternalStore, type ReactNode } from 'react';
import { ICONS } from './icons.js';
import { countLabel, filterSections, searchIsEmpty, visibleCount } from './sidebar.ts';
import './app-shell.css';
import './sidebar.css';

export type Connection = 'connected' | 'offline' | 'local' | 'waiting';
export type ShellItem = { id: string; label: string; icon: string | ReactNode; alert?:boolean; badge?: number | string; href?: string; disabled?: boolean; pressed?: boolean; onSelect?: () => void };
export type ShellSection = { id: string; title?: string; items: ShellItem[] };
export type Brand = { name: string; suffix?: string; mark?: string | ReactNode };
export type Profile = { name: string; detail?: string; avatar?: string | ReactNode; connection?: Connection };
export type Status = { name: string; connection?: Connection; message?: string | ReactNode; company?: string };

const remembered = (key: string, fallback: boolean) => { try { const v = localStorage.getItem(key); return v ? v === '1' : fallback; } catch { return fallback; } };
const remember = (key: string, on: boolean) => { try { localStorage.setItem(key, on ? '1' : '0'); } catch { /* a device preference only */ } };
const mobileNavigation = window.matchMedia('(max-width: 680px)');
function subscribeToNavigationWidth(listener: () => void) {
  mobileNavigation.addEventListener('change', listener);
  return () => mobileNavigation.removeEventListener('change', listener);
}

/* The three glyphs the Hermes sidebar has that Aether's icon folder does not: search, the bell and the droid.
   Drawn as 24-cell strokes in the same hand as icons.js (currentColor, 1.7 stroke). */
const GLYPHS = {
  search: <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round"><circle cx="10.5" cy="10.5" r="6.5" /><path d="m15.5 15.5 5 5" /></svg>,
  bell: <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round"><path d="M6 16V11a6 6 0 0 1 12 0v5l1.5 2h-15z" /><path d="M10 20.5a2 2 0 0 0 4 0" /></svg>,
  robot: <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round"><rect x="5" y="8" width="14" height="10" rx="2.5" /><path d="M12 8V5m-3 0h6" /><circle cx="12" cy="3.5" r="1.5" /><path d="M9 12.5h.5M14.5 12.5h.5M9.5 15.5h5" /><path d="M5 11H3.5v4M19 11h1.5v4" /></svg>,
} satisfies Record<string, ReactNode>;

export function Icon({ name }: { name: string | ReactNode }) {
  if (typeof name !== 'string') return <span className="nx-icon" aria-hidden="true">{name}</span>;
  const glyph = (ICONS as Record<string, string>)[name];
  if (glyph) return <span className="nx-icon" aria-hidden="true" dangerouslySetInnerHTML={{ __html: glyph }} />;   // repository-owned SVG, never user data
  return <span className="nx-icon" aria-hidden="true">{(GLYPHS as Record<string, ReactNode>)[name] ?? null}</span>;
}

/** What a row shows at its right end: a count only when there is something to count, as Hermes's Inbox row does. */
export function RowTrailing({ item, count }: { item?: ShellItem; count?: number | null }) {
  const n = count !== undefined && count !== null ? count : visibleCount(item?.badge);
  if (n === null) return null;
  return <span className="nx-count" aria-label={`${n} unread`}>{countLabel(n)}</span>;
}

export function Row({ item, current, onSelect, className }: { item: ShellItem; current?: boolean; onSelect?: (id: string) => void; className?: string }) {
  const go = () => { item.onSelect ? item.onSelect() : onSelect?.(item.id); };
  const body = <><Icon name={item.icon} />{item.alert&&<i className="nx-nav-alert" aria-label="Needs attention"/>}<span className="nx-label">{item.label}</span><RowTrailing item={item} /></>;
  const shared = { className: className ?? 'nx-row', title: item.label, 'aria-label': item.label, 'aria-current': current ? 'page' as const : undefined };
  return item.href && !item.disabled
    ? <a {...shared} href={item.href} target="_blank" rel="noreferrer">{body}</a>
    : <button {...shared} type="button" disabled={item.disabled} aria-pressed={item.pressed} onClick={go}>{body}</button>;
}

function Section({ id, section, current, onSelect }: { id: string; section: ShellSection; current?: string; onSelect?: (id: string) => void }) {
  const key = `nx-shell-${id}-${section.id}`;
  const [open, setOpen] = useState(() => remembered(key, true));
  const toggle = () => { setOpen(!open); remember(key, !open); };
  return (
    <nav className="nx-section" aria-label={section.title ?? 'Navigation'}>
      {section.title ? <button type="button" className="nx-caption" aria-expanded={open} aria-label={`${open ? 'Hide' : 'Show'} ${section.title}`} onClick={toggle}>
        <span>{section.title}</span><Icon name={open ? 'chevron-down' : 'chevron-right'} /></button> : null}
      <div className="nx-section-items" hidden={!open}>{section.items.map(it => <Row key={it.id} item={it} current={it.id === current} onSelect={onSelect} />)}</div>
    </nav>
  );
}

export function AppShell({ id, brand, sections, current, onSelect, tools, settings, apps, profile, status, closeNavigationRequest, onFooter, palette, account, notifications = 0, addons = [], children }: {
  /** Stable key: the rail and each section's open state are remembered per app on this device. */
  id: string;
  brand: Brand;
  sections: ShellSection[];
  current?: string;
  onSelect?: (id: string) => void;
  /** Rows above Settings (Aether Studio: Administration, Sign out). */
  tools?: ShellItem[];
  settings?: ShellItem;
  apps?: ShellItem;
  /** Unread notifications for the Notifications row above Settings; 0 hides the count. The gateway has no such
      value yet, so the app passes it (default 0). */
  notifications?: number;
  account?:string;
  closeNavigationRequest?:number;
  onFooter?:(panel:'notifications'|'account',anchor:HTMLElement)=>void;
  palette?:Pick<Parameters<typeof SearchPalette>[0],'load'|'select'>;
  addons?: ShellItem[];

  profile?: Profile;
  status?: Status;
  children: ReactNode;
}) {
  const [rail, setRail] = useState(() => remembered(`nx-shell-${id}-rail`, false));
  const toggle = () => { setRail(!rail); remember(`nx-shell-${id}-rail`, !rail); };
  const [drawer, setDrawer] = useState(false);
  const mobile = useSyncExternalStore(subscribeToNavigationWidth, () => mobileNavigation.matches);
  useEffect(()=>{if(closeNavigationRequest)setDrawer(false);},[closeNavigationRequest]);
  const drawerOpen = mobile && drawer;
  const select = (item: string) => { setDrawer(false); onSelect?.(item); };
  const avatar = typeof profile?.avatar === 'string' ? <img src={profile.avatar} alt="" /> : profile?.avatar ?? profile?.name.slice(0, 1);
  // The search field under the brand: it filters the visible rows by label; closing it clears the query.
  const [searchOpen, setSearchOpen] = useState(false);
  const [query, setQuery] = useState('');
  const shown = filterSections(sections, query);
  const searching = query.trim() !== '';
  const closeSearch = () => { setSearchOpen(false); setQuery(''); };
  const toggleSearch = () => { if (searchOpen) closeSearch(); else setSearchOpen(true); };
  const notificationsCount = visibleCount(notifications);
  return (
    <div className="nx-app" data-drawer={drawerOpen} data-sidebar-closed={mobile ? !drawerOpen : rail}>
      {!drawerOpen && <button className="nx-drawer-toggle" aria-label="Open navigation" aria-controls="nexus-navigation"
        aria-expanded={drawerOpen} onClick={() => setDrawer(true)}><Menu size={18} /></button>}
      {drawerOpen && <button className="nx-drawer-shade" aria-label="Dismiss navigation" onClick={()=>setDrawer(false)} />}
      <aside id="nexus-navigation" className="nx-sidebar" aria-label={`${brand.name}${brand.suffix ? ` ${brand.suffix}` : ''} sidebar`}>
        <button type="button" className="nx-nav-switch inside" aria-label="Close navigation" title="Close navigation"
          aria-controls="nexus-navigation" aria-expanded={true} onClick={() => {
            if (mobile) setDrawer(false);
            else toggle();
          }}>
          <b>{brand.name}</b><Icon name="sidebar" />
        </button>
        <div className="nx-brand">
          <button className="nx-mark" type="button" aria-label={mobile ? 'Close navigation' : rail ? 'Expand sidebar' : 'Collapse sidebar'} aria-expanded={mobile ? drawerOpen : !rail} onClick={()=>{closeSearch(); if(mobile) setDrawer(false); else toggle();}}>{typeof brand.mark === 'string' ? <img src={brand.mark} alt="" /> : brand.mark}</button>
          <span className="nx-wordmark"><b>{brand.name}</b>{brand.suffix ? <i>{brand.suffix}</i> : null}</span>
          <button type="button" className="nx-search-toggle" aria-label="Search" aria-expanded={searchOpen} aria-controls="nexus-sidebar-search"
            onClick={toggleSearch}><Icon name={<FooterIcon name="search"/>} /></button>
        </div>
        {searchOpen&&palette?<SearchPalette load={palette.load} select={(id,sid)=>{setDrawer(false);palette.select(id,sid);}} close={closeSearch}
          views={[...sections.flatMap(s=>s.items),...addons,...(settings?[settings]:[])]}/>:searchOpen ? <div className="nx-search" id="nexus-sidebar-search">
          <Icon name="search" />
          <input type="search" aria-label="Search" placeholder="Search" value={query} autoFocus onChange={e => setQuery(e.target.value)}
            onKeyDown={e => { if (e.key === 'Escape') { e.preventDefault(); if (query) setQuery(''); else closeSearch(); } }} />
          <button type="button" className="nx-search-clear" aria-label="Close search" onClick={closeSearch}><Icon name="close" /></button>
        </div> : null}
        <div className="nx-sidebar-body">
          <div className="nx-sections">
            {shown.map(s => <Section key={s.id} id={id} section={s} current={current} onSelect={select} />)}
            {searching && searchIsEmpty(sections, query) ? <p className="nx-search-empty" role="status">No matching items</p> : null}
          </div>
          {addons.length>0&&!searching&&<div className="nx-addon-tabs" aria-label="Market add-ons">
            {addons.map(item=><Row key={item.id} item={item} current={current===item.id} onSelect={select}/>)}
          </div>}
        </div>
        <div className="nx-sidebar-footer">
          {tools?.length ? <div className="nx-tools">{tools.map(t => <Row key={t.id} item={t} current={t.id === current} onSelect={select} />)}</div> : null}
          <button type="button" className="nx-row nx-notifications" aria-label="Notifications" title="Notifications"
            onClick={e=>onFooter?onFooter('notifications',e.currentTarget):select('inbox')}>
            <Icon name={<FooterIcon name="bell" />} /><span className="nx-label">Notifications</span><RowTrailing count={notificationsCount} />
          </button>
          <button className="nx-row" type="button" aria-label={account||"Sign in"} title={account||"Sign in"} disabled={!onFooter} onClick={e=>onFooter?.('account',e.currentTarget)}>
            <Icon name={<FooterIcon name="user" />} /><span className="nx-label">{account||"Sign in"}</span>
          </button>
          {settings || apps ? <div className="nx-settings">
            {settings ? <Row item={{...settings,icon:<FooterIcon name="settings-cog" />}} current={settings.id === current} onSelect={select} /> : null}
            {apps ? <Row item={apps} current={apps.id === current} onSelect={select} /> : null}
          </div> : null}
          {profile && mobile ? <div className="nx-profile" title={`${profile.name}${profile.detail ? ` · ${profile.detail}` : ''}`}>
            <span className="nx-avatar" aria-hidden="true">{avatar}</span>
            <span className="nx-profile-text"><b>{profile.name}</b>{profile.detail ? <span>{profile.connection ? <i className="nx-dot" data-connection={profile.connection} /> : null}{profile.detail}</span> : null}</span>
          </div> : null}
        </div>
      </aside>
      <main className="nx-main">
        {children}
      </main>
      {status ? <footer className="nx-status" role="group" aria-label="Status bar">
        <i className="nx-dot" data-connection={status.connection ?? 'local'} /><span className="nx-status-name">{status.name}</span>
        <span className="nx-status-message">{status.message ?? ''}</span>
        {status.company ? <span className="nx-status-company">{status.company}</span> : null}
      </footer> : null}
    </div>
  );
}