import {NavIcon} from '../registry/NavIcon.tsx';
import {usePhoneTabs,PhoneEditor} from '../registry/PhoneTabs.tsx';
import {
  Bell,
  BookOpen,
  Bot,
  Briefcase,
  Building2,
  Clock,
  FileText,
  Inbox,
  Laptop,
  Menu,
  MessageSquare,
  MoreHorizontal,
  Plug,
  ScrollText,
  Search,
  Settings,
  User,
  X,
} from 'lucide-react';
import { useEffect, useState, type ReactNode } from 'react';
import {
  ADDON_DESTINATIONS,
  CORE_DESTINATIONS,
  FOOTER_DESTINATIONS,
  SECONDARY_DESTINATIONS,
  type DestinationDef,
  type DestinationIconId,
} from '../registry/destinations.ts';
import { countLabel, visibleCount } from '../app-shell/sidebar.ts';
import { SearchPalette } from '../app-shell/SearchPalette.tsx';
import { FooterIcon } from '../status/FooterIcon.tsx';
import { ErrorBoundary } from './ErrorBoundary.tsx';

export type ShellNavPalette = Pick<Parameters<typeof SearchPalette>[0], 'load' | 'select'>;

const RAIL_STORAGE_KEY = 'nx-shell-jaeger-ai-rail';

function readInitialCollapsed(): boolean {
  try {
    const saved = localStorage.getItem(RAIL_STORAGE_KEY);
    if (saved === '1') return true;
    if (saved === '0') return false;
  } catch { /* ignore */ }
  // Approved defaults: Desktop (>=1024px) expanded (200px); Tablet (600-1023px) collapsed (64px).
  return typeof window !== 'undefined' && window.innerWidth >= 600 && window.innerWidth < 1024;
}

function saveCollapsed(collapsed: boolean): void {
  try { localStorage.setItem(RAIL_STORAGE_KEY, collapsed ? '1' : '0'); } catch { /* ignore */ }
}

export type AppShellProps = {
  brandName?: string;
  brandSuffix?: string;
  brandMark?: string;
  current: string;
  pinnedAddonIds: string[];
  inboxUnread?: number;
  routinesAlert?: boolean;
  notificationsCount?: number;
  accountLabel?: string;
  palette?: ShellNavPalette;
  searchOpenExternal?: boolean;
  onSearchOpenChange?: (open: boolean) => void;
  toggleSidebarRequest?: number;
  onSelect: (id: string) => void;
  onFooterPopup: (panel: 'notifications' | 'account', anchor: HTMLElement) => void;
  statusBar?: ReactNode;
  children: ReactNode;
};

export function AppShell({
  brandName = 'Jaeger',
  brandSuffix = 'AI',
  brandMark = 'jaeger-mark.svg',
  current,
  pinnedAddonIds,
  inboxUnread = 0,
  routinesAlert = false,
  notificationsCount = 0,
  accountLabel = 'Sign in',
  palette,
  searchOpenExternal,
  onSearchOpenChange,
  toggleSidebarRequest = 0,
  onSelect,
  onFooterPopup,
  statusBar,
  children,
}: AppShellProps) {
  const [collapsed, setCollapsed] = useState<boolean>(readInitialCollapsed);
  const [drawerOpen, setDrawerOpen] = useState(false);
  const [internalSearchOpen, setInternalSearchOpen] = useState(false);
  const [keyboardOpen, setKeyboardOpen] = useState(false);
  const [sideStatus, setSideStatus] = useState(false);
  useEffect(() => {
    const sync = () => {
      const root = document.documentElement;
      const inset = (name: string) => parseFloat(root.style.getPropertyValue(name)) || 0;
      setSideStatus(root.dataset.jaegerHost === 'ios' && (
        inset('--jaeger-status-trailing') > 0 || inset('--jaeger-status-island-bottom') > 0 ||
        (window.innerHeight > window.innerWidth && inset('--jaeger-native-safe-area-right') >= 44)
      ));
    };
    sync();
    window.addEventListener('jaeger:ios-scene', sync);
    window.addEventListener('resize', sync);
    return () => {
      window.removeEventListener('jaeger:ios-scene', sync);
      window.removeEventListener('resize', sync);
    };
  }, []);

  const searchOpen = searchOpenExternal !== undefined ? searchOpenExternal : internalSearchOpen;
  const setSearchOpen = (next: boolean) => {
    setInternalSearchOpen(next);
    onSearchOpenChange?.(next);
  };

  const toggleSidebar = () => {
    setCollapsed((prev) => {
      const next = !prev;
      saveCollapsed(next);
      return next;
    });
  };

  useEffect(() => {
    if (toggleSidebarRequest > 0) toggleSidebar();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [toggleSidebarRequest]);

  useEffect(() => {
    if (!drawerOpen) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') { e.preventDefault(); setDrawerOpen(false); }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [drawerOpen]);

  useEffect(() => {
    const onOpenDrawer = () => setDrawerOpen(true);
    const onToggleDrawer = () => setDrawerOpen((d) => !d);
    window.addEventListener('jaeger:open-nav-drawer', onOpenDrawer);
    window.addEventListener('jaeger:toggle-nav-drawer', onToggleDrawer);
    return () => {
      window.removeEventListener('jaeger:open-nav-drawer', onOpenDrawer);
      window.removeEventListener('jaeger:toggle-nav-drawer', onToggleDrawer);
    };
  }, []);

  useEffect(() => {
    const vv = window.visualViewport;
    const onResize = () => {
      if (!vv || Math.abs(vv.scale - 1) > 0.01) return;
      const covered = window.innerHeight - vv.height > 140;
      const root = document.documentElement.style;
      if (covered) root.setProperty('--jg-typing-height', `${Math.round(vv.height)}px`);
      else root.removeProperty('--jg-typing-height');
      setKeyboardOpen(covered);
    };
    const onIosKeyboard = (e: Event) => {
      const detail = (e as CustomEvent<{ visible?: boolean }>).detail;
      if (typeof detail?.visible === 'boolean') setKeyboardOpen(detail.visible);
    };
    onResize();
    vv?.addEventListener('resize', onResize, { passive: true });
    window.addEventListener('resize', onResize, { passive: true });
    window.addEventListener('orientationchange', onResize, { passive: true });
    window.addEventListener('jaeger:ios-keyboard', onIosKeyboard);
    return () => {
      document.documentElement.style.removeProperty('--jg-typing-height');
      vv?.removeEventListener('resize', onResize);
      window.removeEventListener('resize', onResize);
      window.removeEventListener('orientationchange', onResize);
      window.removeEventListener('jaeger:ios-keyboard', onIosKeyboard);
    };
  }, []);

  const select = (id: string) => {
    setDrawerOpen(false);
    onSelect(id);
  };

  const [tabs,changeTabs] = usePhoneTabs();
  const pinnedAddons = ADDON_DESTINATIONS.filter((d) => pinnedAddonIds.includes(d.id));
  const notifVisible = visibleCount(notificationsCount);
  const inboxVisible = visibleCount(inboxUnread);

  function renderNavRow(dest: DestinationDef) {
    const isCurrent = current === dest.id;
    const badge = dest.id === 'inbox' ? inboxVisible : null;
    const alert = dest.id === 'routines' && routinesAlert;
    return (
      <button
        key={dest.id}
        type="button"
        className="jg-nav-row"
        title={dest.label}
        aria-label={dest.label}
        aria-current={isCurrent ? 'page' : undefined}
        onClick={() => select(dest.id)}
      >
        <span className="jg-nav-icon" aria-hidden="true"><NavIcon id={dest.icon} /></span>
        {alert && <i className="jg-nav-alert-dot" aria-hidden="true" />}
        <span className="jg-nav-label">{dest.label}</span>
        {badge !== null && <span className="jg-nav-count" aria-label={`${badge} unread`}>{countLabel(badge)}</span>}
      </button>
    );
  }

  const paletteViews = [
    ...CORE_DESTINATIONS,
    ...SECONDARY_DESTINATIONS,
    ...ADDON_DESTINATIONS,
    ...FOOTER_DESTINATIONS,
  ].map((d) => ({ id: d.id, label: d.label, icon: <NavIcon id={d.icon} /> }));

  return (
    <div
      className="jg-shell"
      data-sidebar-collapsed={collapsed}
      data-drawer={drawerOpen}
      data-keyboard-open={keyboardOpen}
      data-side-status={sideStatus}
    >
      {/* Mobile Compact Header (< 600px) */}
      <header className="jg-mobile-header jg-glass-material" aria-label="Mobile navigation">
        <button
          type="button"
          className="jg-mobile-btn"
          aria-label="Open navigation"
          aria-expanded={drawerOpen}
          onClick={() => setDrawerOpen(true)}
        >
          <Menu size={20} strokeWidth={1.75} />
        </button>
        <span className="jg-mobile-title">{brandName} {brandSuffix}</span>
        <button
          type="button"
          className="jg-mobile-btn"
          aria-label="Search"
          onClick={() => setSearchOpen(true)}
        >
          <Search size={18} strokeWidth={1.75} />
        </button>
      </header>

      <button
        type="button"
        className="jg-mobile-drawer-shade"
        aria-label="Dismiss navigation"
        onClick={() => setDrawerOpen(false)}
      />

      {/* Primary Left Sidebar (Hermes-faithful rail <-> expanded sidebar) */}
      <aside id="jaeger-navigation" className="jg-sidebar" aria-label={`${brandName} ${brandSuffix} navigation`}>
        <div className="jg-brand-row">
          <button
            type="button"
            className="jg-brand-mark"
            aria-label={drawerOpen ? 'Close navigation' : collapsed ? 'Expand sidebar' : 'Collapse sidebar'}
            aria-expanded={drawerOpen || !collapsed}
            title={collapsed ? 'Expand sidebar (⌘B)' : 'Collapse sidebar (⌘B)'}
            onClick={() => {
              setSearchOpen(false);
              if (drawerOpen) setDrawerOpen(false);
              else toggleSidebar();
            }}
          >
            <img src={brandMark} alt="" />
          </button>
          <span className="jg-wordmark">
            {brandName}
            {brandSuffix ? <i>{brandSuffix}</i> : null}
          </span>
          <button
            type="button"
            className="jg-search-btn"
            aria-label="Search (⌘K)"
            title="Search (⌘K)"
            aria-expanded={searchOpen}
            onClick={() => setSearchOpen(!searchOpen)}
          >
            <Search size={16} strokeWidth={1.75} aria-hidden="true" />
          </button>
        </div>

        <div className="jg-sidebar-scroll">
          <nav className="jg-nav-group" aria-label="Primary navigation">
            {CORE_DESTINATIONS.map(renderNavRow)}
          </nav>

          {SECONDARY_DESTINATIONS.length > 0 && (
            <>
              <div className="jg-nav-divider" role="separator" />
              <nav className="jg-nav-group" aria-label="Agent and knowledge">
                {SECONDARY_DESTINATIONS.map(renderNavRow)}
              </nav>
            </>
          )}

          {drawerOpen && <PhoneEditor tabs={tabs} change={changeTabs} />}
          {pinnedAddons.length > 0 && (
            <>
              <div className="jg-nav-divider" role="separator" />
              <nav className="jg-nav-group" aria-label="Pinned Jaeger Market modules">
                {pinnedAddons.map(renderNavRow)}
              </nav>
            </>
          )}
        </div>

        <div className="jg-sidebar-footer">
          <button
            type="button"
            className="jg-nav-row"
            aria-label="Notifications"
            title="Notifications"
            onClick={(e) => onFooterPopup('notifications', e.currentTarget)}
          >
            <span className="jg-nav-icon" aria-hidden="true"><Bell size={18} strokeWidth={1.75} /></span>
            <span className="jg-nav-label">Notifications</span>
            {notifVisible !== null && <span className="jg-nav-count" aria-label={`${notifVisible} unread`}>{countLabel(notifVisible)}</span>}
          </button>

          <button
            type="button"
            className="jg-nav-row"
            aria-label={accountLabel}
            title={accountLabel}
            onClick={(e) => onFooterPopup('account', e.currentTarget)}
          >
            <span className="jg-nav-icon" aria-hidden="true"><User size={18} strokeWidth={1.75} /></span>
            <span className="jg-nav-label">{accountLabel}</span>
          </button>

          <button
            type="button"
            className="jg-nav-row"
            aria-label="Settings"
            title="Settings (⌘,)"
            aria-current={current === 'settings' ? 'page' : undefined}
            onClick={() => select('settings')}
          >
            <span className="jg-nav-icon" aria-hidden="true"><Settings size={18} strokeWidth={1.75} /></span>
            <span className="jg-nav-label">Settings</span>
          </button>
        </div>
      </aside>

      {/* Main Framed Canvas */}
      <main className="jg-main">
        <ErrorBoundary scope="Workspace view">
          {children}
        </ErrorBoundary>
      </main>

      {/* Mobile Floating Liquid Glass Bottom Capsule (< 600px) */}
      <nav className="jg-mobile-bottom-bar mobile-capsule jg-glass-popover" aria-label="Mobile tabs">
        {tabs.map((t) => {
          const isMore = t.id === 'more';
          const active = isMore ? drawerOpen || !tabs.some(d=>d.id===current) : !drawerOpen && current === t.id;
          return (
            <button
              key={t.id}
              type="button"
              className="jg-mobile-tab"
              aria-current={active ? 'page' : undefined}
              onClick={() => (isMore ? setDrawerOpen((d) => !d) : select(t.id))}
            >
              <NavIcon id={t.icon} />
              <span>{t.phoneLabel ?? t.label}</span>
            </button>
          );
        })}
      </nav>

      {/* Bottom Status Bar */}
      {statusBar && (
        <footer className="jg-status-bar-frame" role="group" aria-label="Status bar">
          {statusBar}
        </footer>
      )}

      {/* Search & Command Palette mounted at shell root so ⌘K works in all orientations */}
      {searchOpen && palette && (
        <SearchPalette
          load={palette.load}
          select={(itemId, sid) => {
            setDrawerOpen(false);
            setSearchOpen(false);
            palette.select(itemId, sid);
          }}
          close={() => setSearchOpen(false)}
          views={paletteViews}
        />
      )}
    </div>
  );
}

// Unused icon reference guard for future mobile sheet extensions
export const _SHELL_ICONS = { Clock, FileText, Inbox, Plug, X };
