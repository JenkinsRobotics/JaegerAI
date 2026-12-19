import { SearchPalette } from './SearchPalette.tsx';
import { FooterIcon } from '../status/FooterIcon.tsx';
import {
  BookOpen,
  Bot,
  Briefcase,
  Building2,
  Clapperboard,
  Clock,
  Inbox,
  Laptop,
  Menu,
  MessageSquare,
  MoreHorizontal,
  Plug,
  ScrollText,
  Settings,
  X,
} from 'lucide-react';
import { useEffect, useState, type ReactNode } from 'react';
import { ICONS } from './icons.js';
import { countLabel, filterSections, searchIsEmpty, visibleCount } from './sidebar.ts';
import './app-shell.css';
import './sidebar.css';

export type Connection = 'connected' | 'offline' | 'local' | 'waiting';
export type ShellItem = { id: string; label: string; icon: string | ReactNode; alert?: boolean; badge?: number | string; href?: string; disabled?: boolean; pressed?: boolean; onSelect?: () => void };
export type ShellSection = { id: string; title?: string; items: ShellItem[] };
export type Brand = { name: string; suffix?: string; mark?: string | ReactNode };
export type Profile = { name: string; detail?: string; avatar?: string | ReactNode; connection?: Connection };
export type Status = { name: string; connection?: Connection; message?: string | ReactNode; company?: string };

const remembered = (key: string, fallback: boolean) => { try { const v = localStorage.getItem(key); return v ? v === '1' : fallback; } catch { return fallback; } };
const remember = (key: string, on: boolean) => { try { localStorage.setItem(key, on ? '1' : '0'); } catch { /* a device preference only */ } };

const GLYPHS = {
  search: <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round"><circle cx="10.5" cy="10.5" r="6.5" /><path d="m15.5 15.5 5 5" /></svg>,
  bell: <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round"><path d="M6 16V11a6 6 0 0 1 12 0v5l1.5 2h-15z" /><path d="M10 20.5a2 2 0 0 0 4 0" /></svg>,
  robot: <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round"><rect x="5" y="8" width="14" height="10" rx="2.5" /><path d="M12 8V5m-3 0h6" /><circle cx="12" cy="3.5" r="1.5" /><path d="M9 12.5h.5M14.5 12.5h.5M9.5 15.5h5" /><path d="M5 11H3.5v4M19 11h1.5v4" /></svg>,
} satisfies Record<string, ReactNode>;

export function Icon({ name }: { name: string | ReactNode }) {
  if (typeof name !== 'string') return <span className="nx-icon" aria-hidden="true">{name}</span>;
  const glyph = (ICONS as Record<string, string>)[name];
  if (glyph) return <span className="nx-icon" aria-hidden="true" dangerouslySetInnerHTML={{ __html: glyph }} />;
  return <span className="nx-icon" aria-hidden="true">{(GLYPHS as Record<string, ReactNode>)[name] ?? null}</span>;
}

export function RowTrailing({ item, count }: { item?: ShellItem; count?: number | null }) {
  const n = count !== undefined && count !== null ? count : visibleCount(item?.badge);
  if (n === null) return null;
  return <span className="nx-count" aria-label={`${n} unread`}>{countLabel(n)}</span>;
}

export function Row({ item, current, onSelect, className }: { item: ShellItem; current?: boolean; onSelect?: (id: string) => void; className?: string }) {
  const go = () => { item.onSelect ? item.onSelect() : onSelect?.(item.id); };
  const body = <><Icon name={item.icon} />{item.alert && <i className="nx-nav-alert" aria-label="Needs attention" />}<span className="nx-label">{item.label}</span><RowTrailing item={item} /></>;
  const shared = { className: className ?? 'nx-row', title: item.label, 'aria-label': item.label, 'aria-current': current ? 'page' as const : undefined };
  return item.href && !item.disabled
    ? <a {...shared} href={item.href} target="_blank" rel="noreferrer">{body}</a>
    : <button {...shared} type="button" disabled={item.disabled} aria-pressed={item.pressed} onClick={go}>{body}</button>;
}

function Section({ id, section, current, onSelect, afterItem }: {
  id: string;
  section: ShellSection;
  current?: string;
  onSelect?: (id: string) => void;
  afterItem?: { itemId: string; content: ReactNode };
}) {
  const key = `nx-shell-${id}-${section.id}`;
  const [open, setOpen] = useState(() => remembered(key, true));
  const toggle = () => { setOpen(!open); remember(key, !open); };
  return (
    <nav className="nx-section" aria-label={section.title ?? 'Navigation'}>
      {section.title ? <button type="button" className="nx-caption" aria-expanded={open} aria-label={`${open ? 'Hide' : 'Show'} ${section.title}`} onClick={toggle}>
        <span>{section.title}</span><Icon name={open ? 'chevron-down' : 'chevron-right'} /></button> : null}
      <div className="nx-section-items" hidden={!open}>
        {section.items.map((it) => (
          <div key={it.id} className="nx-section-slot">
            <Row item={it} current={it.id === current} onSelect={onSelect} />
            {afterItem && afterItem.itemId === it.id ? afterItem.content : null}
          </div>
        ))}
      </div>
    </nav>
  );
}

/** Locked 5-slot phone bottom tab bar (Spec D1): Chat · Agents · Work · Research · More. */
export const COMPACT_TABS = [
  { id: 'chat', label: 'Chat', icon: <MessageSquare size={20} strokeWidth={1.75} /> },
  { id: 'agents', label: 'Agents', icon: <Bot size={20} strokeWidth={1.75} /> },
  { id: 'work', label: 'Work', icon: <Briefcase size={20} strokeWidth={1.75} /> },
  { id: 'research', label: 'Research', icon: <BookOpen size={20} strokeWidth={1.75} /> },
  { id: 'more', label: 'More', icon: <MoreHorizontal size={20} strokeWidth={1.75} /> },
] as const;

const MORE_DESTINATIONS = [
  { id: 'studio', label: 'Studio', icon: <Clapperboard size={18} strokeWidth={1.75} /> },
  { id: 'machine', label: 'Machine', icon: <Laptop size={18} strokeWidth={1.75} /> },
  { id: 'settings', label: 'Settings', icon: <Settings size={18} strokeWidth={1.75} /> },
  { id: 'routines', label: 'Routines', icon: <Clock size={18} strokeWidth={1.75} /> },
  { id: 'inbox', label: 'Inbox', icon: <Inbox size={18} strokeWidth={1.75} /> },
  { id: 'connections', label: 'Integrations', icon: <Plug size={18} strokeWidth={1.75} /> },
  { id: 'office', label: 'Live Office', icon: <Building2 size={18} strokeWidth={1.75} /> },
  { id: 'logs', label: 'Logs', icon: <ScrollText size={18} strokeWidth={1.75} /> },
];

export function AppShell({ id, brand, sections, current, onSelect, afterItem, tools, settings, apps, profile, status, closeNavigationRequest, onFooter, palette, account, notifications = 0, addons = [], children }: {
  id: string;
  brand: Brand;
  sections: ShellSection[];
  current?: string;
  onSelect?: (id: string) => void;
  afterItem?: { itemId: string; content: ReactNode };
  tools?: ShellItem[];
  settings?: ShellItem;
  apps?: ShellItem;
  notifications?: number;
  account?: string;
  closeNavigationRequest?: number;
  onFooter?: (panel: 'notifications' | 'account', anchor: HTMLElement) => void;
  palette?: Pick<Parameters<typeof SearchPalette>[0], 'load' | 'select'>;
  addons?: ShellItem[];
  profile?: Profile;
  status?: Status;
  children: ReactNode;
}) {
  const [rail, setRail] = useState(() => remembered(`nx-shell-${id}-rail`, false));
  const toggleRail = () => { setRail((r) => { const next = !r; remember(`nx-shell-${id}-rail`, next); return next; }); };
  const [drawer, setDrawer] = useState(false);
  const [moreOpen, setMoreOpen] = useState(false);
  const [keyboardOpen, setKeyboardOpen] = useState(false);

  useEffect(() => { if (closeNavigationRequest) { setDrawer(false); setMoreOpen(false); } }, [closeNavigationRequest]);

  // Allow the compact floating glass header to open the single shared navigation drawer without prop-drilling.
  useEffect(() => {
    const onOpenDrawer = () => setDrawer(true);
    const onToggleDrawer = () => setDrawer((d) => !d);
    window.addEventListener('jaeger:open-nav-drawer', onOpenDrawer);
    window.addEventListener('jaeger:toggle-nav-drawer', onToggleDrawer);
    return () => {
      window.removeEventListener('jaeger:open-nav-drawer', onOpenDrawer);
      window.removeEventListener('jaeger:toggle-nav-drawer', onToggleDrawer);
    };
  }, []);

  // Hide the phone bottom tab bar while the software keyboard is open (visualViewport).
  useEffect(() => {
    const vv = window.visualViewport;
    if (!vv) return;
    const check = () => {
      const shrink = window.innerHeight - vv.height;
      setKeyboardOpen(shrink > 140);
    };
    vv.addEventListener('resize', check);
    return () => vv.removeEventListener('resize', check);
  }, []);

  const select = (item: string) => {
    setDrawer(false);
    setMoreOpen(false);
    onSelect?.(item);
  };

  const avatar = typeof profile?.avatar === 'string' ? <img src={profile.avatar} alt="" /> : profile?.avatar ?? profile?.name.slice(0, 1);
  const [searchOpen, setSearchOpen] = useState(false);
  const [query, setQuery] = useState('');
  const shown = filterSections(sections, query);
  const searching = query.trim() !== '';
  const closeSearch = () => { setSearchOpen(false); setQuery(''); };
  const toggleSearch = () => { if (searchOpen) closeSearch(); else setSearchOpen(true); };
  const notificationsCount = visibleCount(notifications);

  const activeCompactTab = current === 'chat' || current === 'agents' || current === 'work' || current === 'research'
    ? current
    : current === 'routines' || current === 'inbox' || current === 'office'
      ? 'work'
      : current === 'library' || current === 'feed'
        ? 'research'
        : 'more';

  // Zero JS breakpoint branching: ONE persistent DOM tree styled by CSS Grid + media/container queries (Spec §D.3).
  return (
    <div
      className="nx-app"
      data-drawer={drawer}
      data-sidebar-closed={rail}
      data-keyboard-open={keyboardOpen}
      data-more-open={moreOpen}
    >
      <button
        type="button"
        className="nx-drawer-toggle"
        aria-label="Open navigation"
        aria-controls="nexus-navigation"
        aria-expanded={drawer}
        onClick={() => setDrawer(true)}
      >
        <Menu size={20} strokeWidth={1.75} />
      </button>
      <button
        type="button"
        className="nx-drawer-shade"
        aria-label="Dismiss navigation"
        onClick={() => setDrawer(false)}
      />
      <aside id="nexus-navigation" className="nx-sidebar" aria-label={`${brand.name}${brand.suffix ? ` ${brand.suffix}` : ''} sidebar`}>
        <button
          type="button"
          className="nx-nav-switch inside"
          aria-label="Close navigation"
          title="Close navigation"
          aria-controls="nexus-navigation"
          aria-expanded={true}
          onClick={() => { setDrawer(false); toggleRail(); }}
        >
          <b>{brand.name}</b><Icon name="sidebar" />
        </button>
        <div className="nx-brand">
          <button
            className="nx-mark"
            type="button"
            aria-label={drawer ? 'Close navigation' : rail ? 'Expand sidebar' : 'Collapse sidebar'}
            aria-expanded={drawer || !rail}
            onClick={() => { closeSearch(); if (drawer) setDrawer(false); else toggleRail(); }}
          >
            {typeof brand.mark === 'string' ? <img src={brand.mark} alt="" /> : brand.mark}
          </button>
          <span className="nx-wordmark"><b>{brand.name}</b>{brand.suffix ? <i>{brand.suffix}</i> : null}</span>
          <button
            type="button"
            className="nx-search-toggle"
            aria-label="Search"
            aria-expanded={searchOpen}
            aria-controls="nexus-sidebar-search"
            onClick={toggleSearch}
          >
            <Icon name={<FooterIcon name="search" />} />
          </button>
        </div>
        {searchOpen && palette ? (
          <SearchPalette
            load={palette.load}
            select={(itemId, sid) => { setDrawer(false); palette.select(itemId, sid); }}
            close={closeSearch}
            views={[...sections.flatMap((s) => s.items), ...addons, ...(settings ? [settings] : [])]}
          />
        ) : searchOpen ? (
          <div className="nx-search" id="nexus-sidebar-search">
            <Icon name="search" />
            <input
              type="search"
              aria-label="Search"
              placeholder="Search"
              value={query}
              autoFocus
              onChange={(e) => setQuery(e.target.value)}
              onKeyDown={(e) => { if (e.key === 'Escape') { e.preventDefault(); if (query) setQuery(''); else closeSearch(); } }}
            />
            <button type="button" className="nx-search-clear" aria-label="Close search" onClick={closeSearch}><Icon name="close" /></button>
          </div>
        ) : null}
        <div className="nx-sidebar-body">
          <div className="nx-sections">
            {shown.map((s) => <Section key={s.id} id={id} section={s} current={current} onSelect={select} afterItem={searching ? undefined : afterItem} />)}
            {searching && searchIsEmpty(sections, query) ? <p className="nx-search-empty" role="status">No matching items</p> : null}
          </div>
          {addons.length > 0 && !searching && (
            <div className="nx-addon-tabs" aria-label="Market add-ons">
              {addons.map((item) => <Row key={item.id} item={item} current={current === item.id} onSelect={select} />)}
            </div>
          )}
        </div>
        <div className="nx-sidebar-footer">
          {tools?.length ? <div className="nx-tools">{tools.map((t) => <Row key={t.id} item={t} current={t.id === current} onSelect={select} />)}</div> : null}
          <button
            type="button"
            className="nx-row nx-notifications"
            aria-label="Notifications"
            title="Notifications"
            onClick={(e) => (onFooter ? onFooter('notifications', e.currentTarget) : select('inbox'))}
          >
            <Icon name={<FooterIcon name="bell" />} /><span className="nx-label">Notifications</span><RowTrailing count={notificationsCount} />
          </button>
          <button
            className="nx-row"
            type="button"
            aria-label={account || 'Sign in'}
            title={account || 'Sign in'}
            disabled={!onFooter}
            onClick={(e) => onFooter?.('account', e.currentTarget)}
          >
            <Icon name={<FooterIcon name="user" />} /><span className="nx-label">{account || 'Sign in'}</span>
          </button>
          {settings || apps ? (
            <div className="nx-settings">
              {settings ? <Row item={{ ...settings, icon: <FooterIcon name="settings-cog" /> }} current={settings.id === current} onSelect={select} /> : null}
              {apps ? <Row item={apps} current={apps.id === current} onSelect={select} /> : null}
            </div>
          ) : null}
          {profile ? (
            <div className="nx-profile" title={`${profile.name}${profile.detail ? ` · ${profile.detail}` : ''}`}>
              <span className="nx-avatar" aria-hidden="true">{avatar}</span>
              <span className="nx-profile-text">
                <b>{profile.name}</b>
                {profile.detail ? <span>{profile.connection ? <i className="nx-dot" data-connection={profile.connection} /> : null}{profile.detail}</span> : null}
              </span>
            </div>
          ) : null}
        </div>
      </aside>
      <main className="nx-main">
        {children}
      </main>
      {/* 5-slot Phone Bottom Tab Bar (Compact <600px) -> transforms to 56px Left Rail in short landscape (<500px height) */}
      <nav className="nx-bottom-bar" aria-label="Primary navigation">
        {COMPACT_TABS.map((tab) => {
          const isMore = tab.id === 'more';
          const isActive = isMore ? moreOpen || activeCompactTab === 'more' : !moreOpen && activeCompactTab === tab.id;
          return (
            <button
              key={tab.id}
              type="button"
              className="nx-bottom-tab"
              aria-current={isActive ? 'page' : undefined}
              aria-expanded={isMore ? moreOpen : undefined}
              onClick={() => {
                if (isMore) setMoreOpen((o) => !o);
                else select(tab.id);
              }}
            >
              <span className="nx-bottom-tab-icon" aria-hidden="true">{tab.icon}</span>
              <span className="nx-bottom-tab-label">{tab.label}</span>
            </button>
          );
        })}
      </nav>
      {moreOpen && (
        <>
          <button type="button" className="nx-more-shade" aria-label="Close More menu" onClick={() => setMoreOpen(false)} />
          <div className="nx-more-sheet" role="dialog" aria-label="More destinations">
            <div className="nx-more-sheet-head">
              <strong>More</strong>
              <button type="button" className="nx-more-close" aria-label="Close" onClick={() => setMoreOpen(false)}>
                <X size={18} strokeWidth={1.75} />
              </button>
            </div>
            <div className="nx-more-grid">
              {MORE_DESTINATIONS.map((item) => (
                <button
                  key={item.id}
                  type="button"
                  className="nx-more-item"
                  aria-current={current === item.id ? 'page' : undefined}
                  onClick={() => select(item.id)}
                >
                  <span className="nx-more-item-icon" aria-hidden="true">{item.icon}</span>
                  <span>{item.label}</span>
                </button>
              ))}
            </div>
          </div>
        </>
      )}
      {status ? (
        <footer className="nx-status" role="group" aria-label="Status bar">
          <i className="nx-dot" data-connection={status.connection ?? 'local'} /><span className="nx-status-name">{status.name}</span>
          <span className="nx-status-message">{status.message ?? ''}</span>
          {status.company ? <span className="nx-status-company">{status.company}</span> : null}
        </footer>
      ) : null}
    </div>
  );
}

