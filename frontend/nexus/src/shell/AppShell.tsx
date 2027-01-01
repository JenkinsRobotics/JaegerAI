import { workKey, type WorkItem } from '../work/workNavigation.ts';
import {usePhoneTabs} from '../registry/PhoneTabs.tsx';
import {ModePicker} from './InterfaceMode.tsx';
import {NavIcon} from '../registry/NavIcon.tsx';
import {
  Bell,
  BookOpen,
  Bot,
  Briefcase,
  Building2,
  ChevronLeft,
  Clock,
  FileText, Folder,
  Inbox,
  Laptop,
  ListFilter,
  Menu,
  MessageSquare,
  MoreHorizontal,
  Plug,
  ScrollText,
  Search,
  Settings,
  SlidersHorizontal,
  SquarePen,
  User,
  X,
} from 'lucide-react';
import { useEffect, useState, type ReactNode } from 'react';
import {
  ADDON_DESTINATIONS,
  CORE_DESTINATIONS,
  ALL_DESTINATIONS,
  type DestinationDef,
  type DestinationIconId,
} from '../registry/destinations.ts';
import { countLabel, visibleCount } from '../app-shell/sidebar.ts';
import { SearchPalette } from '../app-shell/SearchPalette.tsx';
import { FooterIcon } from '../status/FooterIcon.tsx';
import { ErrorBoundary } from './ErrorBoundary.tsx';

export type ShellNavPalette = Pick<Parameters<typeof SearchPalette>[0], 'load' | 'select'>;

const RAIL_STORAGE_KEY = 'nx-shell-jaeger-ai-rail';

function hasSavedCollapsed(): boolean {
  try {
    const saved = localStorage.getItem(RAIL_STORAGE_KEY);
    return saved === '1' || saved === '0';
  } catch {
    return false;
  }
}

function defaultCollapsedForWidth(width: number): boolean {
  // Desktop (>1080px) expanded; Internal Unfolded Duo / Tablet (600-1080px) collapsed icon rail.
  return width >= 600 && width <= 1080;
}

function readInitialCollapsed(): boolean {
  try {
    const saved = localStorage.getItem(RAIL_STORAGE_KEY);
    if (saved === '1') return true;
    if (saved === '0') return false;
  } catch { /* ignore */ }
  return typeof window !== 'undefined' && defaultCollapsedForWidth(window.innerWidth);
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
  bookmarks: WorkItem[];
  onBookmark: (item: WorkItem) => void;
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
  pinnedAddonIds, bookmarks, onBookmark,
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
  const [coverTreeOpen, setCoverTreeOpen] = useState(false);
  const [coverDiffCount, setCoverDiffCount] = useState(0);

  useEffect(() => {
    document.documentElement.dataset.coverTree = coverTreeOpen ? 'true' : 'false';
  }, [coverTreeOpen]);

  useEffect(() => {
    const onSetTree = (e: Event) => {
      const open = (e as CustomEvent<{ open?: boolean }>).detail?.open;
      if (typeof open === 'boolean') setCoverTreeOpen(open);
    };
    const onDiffCount = (e: Event) => {
      const count = (e as CustomEvent<{ count?: number }>).detail?.count;
      if (typeof count === 'number' && Number.isFinite(count)) setCoverDiffCount(Math.max(0, count));
    };
    window.addEventListener('jaeger:cover-tree-set', onSetTree);
    window.addEventListener('jaeger:session-diff-count', onDiffCount);
    return () => {
      window.removeEventListener('jaeger:cover-tree-set', onSetTree);
      window.removeEventListener('jaeger:session-diff-count', onDiffCount);
    };
  }, []);
  useEffect(() => {
    const sync = () => {
      const root = document.documentElement;
      const inset = (name: string) => parseFloat(root.style.getPropertyValue(name)) || 0;
      const edge = root.dataset.islandEdge;
      setSideStatus(
        edge === 'right' ||
        edge === 'left' ||
        (root.dataset.jaegerHost === 'ios' && (
          inset('--jaeger-status-trailing') > 0 ||
          inset('--jaeger-status-island-bottom') > 0 ||
          inset('--jaeger-native-safe-area-right') >= 38 ||
          inset('--jaeger-native-safe-area-left') >= 38
        )),
      );
      if (!hasSavedCollapsed()) {
        setCollapsed(defaultCollapsedForWidth(window.innerWidth));
      }
    };
    sync();
    window.addEventListener('jaeger:ios-scene', sync);
    window.addEventListener('resize', sync);
    window.addEventListener('orientationchange', sync);
    return () => {
      window.removeEventListener('jaeger:ios-scene', sync);
      window.removeEventListener('resize', sync);
      window.removeEventListener('orientationchange', sync);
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
    const onCloseCoverTree = () => setCoverTreeOpen(false);
    window.addEventListener('jaeger:open-nav-drawer', onOpenDrawer);
    window.addEventListener('jaeger:toggle-nav-drawer', onToggleDrawer);
    window.addEventListener('jaeger:close-cover-tree', onCloseCoverTree);
    return () => {
      window.removeEventListener('jaeger:open-nav-drawer', onOpenDrawer);
      window.removeEventListener('jaeger:toggle-nav-drawer', onToggleDrawer);
      window.removeEventListener('jaeger:close-cover-tree', onCloseCoverTree);
    };
  }, []);

  useEffect(() => {
    const vv = window.visualViewport;
    const root = document.documentElement.style;
    let nativeHeight = 0;
    let restingHeight = window.innerHeight;
    let restingWidth = window.innerWidth;
    const reset = () => {
      root.removeProperty('--jg-typing-height');
      root.removeProperty('--jg-typing-top');
      root.removeProperty('--jg-keyboard-inset');
    };
    let rafScroll = 0;
    const lockTop = () => {
      if (window.scrollY > 0 || (vv?.offsetTop ?? 0) > 0) {
        window.scrollTo(0, 0);
      }
    };
    const onResize = () => {
      if (vv && Math.abs(vv.scale - 1) > 0.01) return;
      const layout = window.innerHeight;
      const visual = vv?.height ?? layout;
      const editing = document.activeElement?.matches('textarea,input,[contenteditable=true]');
      if (restingWidth !== window.innerWidth || (!nativeHeight && !editing && layout - visual <= 140)) {
        restingWidth = window.innerWidth;
        restingHeight = layout;
      } else if (!nativeHeight) restingHeight = Math.max(restingHeight, layout);
      const vvDelta = Math.max(0, layout - visual);
      const covered = nativeHeight > 0 || vvDelta > 140;
      if (covered) {
        const inset = Math.max(nativeHeight, vvDelta);
        const safeInset = Math.min(inset, Math.max(0, Math.max(restingHeight, layout) - 240));
        root.setProperty('--jg-keyboard-inset', `${Math.round(safeInset)}px`);
        root.removeProperty('--jg-typing-height');
        root.removeProperty('--jg-typing-top');
        lockTop();
        cancelAnimationFrame(rafScroll);
        rafScroll = requestAnimationFrame(lockTop);
      } else reset();
      setKeyboardOpen(covered);
    };
    const onWindowScroll = () => {
      if (nativeHeight > 0 || (vv && window.innerHeight - vv.height > 140)) lockTop();
    };
    const onIosKeyboard = (e: Event) => {
      const detail = (e as CustomEvent<{ visible: boolean; height: number }>).detail;
      nativeHeight = detail?.visible && Number.isFinite(detail.height) ? Math.max(0, detail.height) : 0;
      onResize();
    };
    onResize();
    vv?.addEventListener('scroll', onResize, { passive: true });
    vv?.addEventListener('resize', onResize, { passive: true });
    window.addEventListener('scroll', onWindowScroll, { passive: true });
    window.addEventListener('resize', onResize, { passive: true });
    window.addEventListener('orientationchange', onResize, { passive: true });
    window.addEventListener('jaeger:ios-keyboard', onIosKeyboard);
    return () => {
      cancelAnimationFrame(rafScroll);
      reset();
      vv?.removeEventListener('scroll', onResize);
      vv?.removeEventListener('resize', onResize);
      window.removeEventListener('scroll', onWindowScroll);
      window.removeEventListener('resize', onResize);
      window.removeEventListener('orientationchange', onResize);
      window.removeEventListener('jaeger:ios-keyboard', onIosKeyboard);
    };
  }, []);

  const select = (id: string) => {
    setDrawerOpen(false);
    setCoverTreeOpen(false);
    onSelect(id);
  };

  const dispatchCoverAction = (action: string) => {
    window.dispatchEvent(new CustomEvent('jaeger:cover-rail-action', { detail: { action } }));
  };

  const [phoneTabs] = usePhoneTabs();
  const shortcuts = phoneTabs.map(tab => tab.id);
  const remaining = CORE_DESTINATIONS.filter(tab => !shortcuts.includes(tab.id));
  const pinnedAddons = ADDON_DESTINATIONS.filter((d) => pinnedAddonIds.includes(d.id));
  const visibleAddons = pinnedAddons.filter(tab => !drawerOpen || !shortcuts.includes(tab.id));
  const notifVisible = visibleCount(notificationsCount);
  const inboxVisible = visibleCount(inboxUnread);

  function renderNavRow(dest: DestinationDef) {
    const isCurrent = current === dest.id;
    const badge = dest.id === 'work' ? inboxVisible : null;
    const alert = dest.id === 'automations' && routinesAlert;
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

  const paletteViews = ALL_DESTINATIONS.map((d) => ({ id: d.id, label: d.label, icon: <NavIcon id={d.icon} /> }));

  return (
    <div
      className="jg-shell"
      data-sidebar-collapsed={collapsed}
      data-drawer={drawerOpen}
      data-keyboard-open={keyboardOpen}
      data-side-status={sideStatus}
      data-cover-tree={coverTreeOpen}
    >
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
            {drawerOpen ? phoneTabs.map(tab => tab.id === 'more'
              ? <div key="more" role="group" aria-label="More">{remaining.map(renderNavRow)}</div>
              : renderNavRow(tab)) : CORE_DESTINATIONS.map(renderNavRow)}
          </nav>

          {(visibleAddons.length > 0 || bookmarks.length > 0) && (
            <>
              <div className="jg-nav-divider" role="separator" />
              <nav className="jg-nav-group" aria-label="Pinned">
                <span className="jg-nav-label jg-pin-heading">Pinned</span>
                {bookmarks.map(item => (
                  <button key={workKey(item)} className="jg-nav-row" type="button" title={item.label}
                    aria-label={item.label} onClick={() => { setDrawerOpen(false); onBookmark(item); }}>
                    <span className="jg-nav-icon" aria-hidden="true">
                      {item.kind === 'project' ? <Folder size={17} /> : <FileText size={17} />}
                    </span>
                    <span className="jg-nav-label">{item.label}</span>
                  </button>
                ))}
                {visibleAddons.map(renderNavRow)}
              </nav>
            </>
          )}
        </div>

        <div className="jg-sidebar-footer">
          <ModePicker />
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

      {/* External Cover Circular Liquid Glass Rail (< 600px & Short Cover Landscape — Zero Top/Bottom Bar Redundancy) */}
      <nav className="jg-cover-rail" aria-label="Quick actions">
        {current === 'chat' && coverTreeOpen ? (
          <>
            <div className="jg-cover-rail-stack">
              <button
                type="button"
                className="jg-cover-circle"
                aria-label="Start a new session"
                title="Start a new session"
                onClick={() => dispatchCoverAction('new-chat')}
              >
                <SquarePen size={17} strokeWidth={1.8} />
              </button>
              <button
                type="button"
                className="jg-cover-circle"
                aria-label="Filter conversations"
                title="Filter conversations"
                onClick={() => dispatchCoverAction('filter')}
              >
                <ListFilter size={17} strokeWidth={1.8} />
              </button>
              <button
                type="button"
                className="jg-cover-circle"
                aria-label="Search conversations"
                title="Search conversations"
                onClick={() => dispatchCoverAction('search')}
              >
                <Search size={17} strokeWidth={1.8} />
              </button>
            </div>
            <button
              type="button"
              className="jg-cover-circle"
              aria-label="Open menu"
              title="Open menu"
              aria-expanded={drawerOpen}
              onClick={() => setDrawerOpen((d) => !d)}
            >
              <Menu size={17} strokeWidth={1.8} />
            </button>
          </>
        ) : current === 'chat' ? (
          <>
            <div className="jg-cover-rail-stack">
              <button
                type="button"
                className="jg-cover-circle"
                aria-label="Agents and Group chats"
                title="Agents & Group chats"
                onClick={() => setCoverTreeOpen(true)}
              >
                <ChevronLeft size={17} strokeWidth={1.8} />
              </button>
              <div className="jg-cover-capsule" role="group" aria-label="Changes and workspace options">
                <button
                  type="button"
                  className="jg-cover-capsule-slot"
                  aria-label={coverDiffCount > 0 ? `Review ${coverDiffCount} changed files` : 'Review changes'}
                  title="Review changes"
                  onClick={() => dispatchCoverAction('review')}
                >
                  <FileText size={15} strokeWidth={1.8} />
                  {coverDiffCount > 0 && <span>{coverDiffCount}</span>}
                </button>
                <button
                  type="button"
                  className="jg-cover-capsule-slot"
                  aria-label="Workspace and session options"
                  title="Workspace & session options"
                  onClick={() => dispatchCoverAction('workspace-sheet')}
                >
                  <MoreHorizontal size={16} strokeWidth={2} />
                </button>
              </div>
            </div>
            <button
              type="button"
              className="jg-cover-circle"
              aria-label="Open menu"
              title="Open menu"
              aria-expanded={drawerOpen}
              onClick={() => setDrawerOpen((d) => !d)}
            >
              <Menu size={17} strokeWidth={1.8} />
            </button>
          </>
        ) : current === 'home' ? (
          <>
            <div className="jg-cover-rail-stack">
              <button
                type="button"
                className="jg-cover-circle"
                aria-label="Back to Chat"
                title="Back to Chat"
                onClick={() => select('chat')}
              >
                <ChevronLeft size={17} strokeWidth={1.8} />
              </button>
              <button
                type="button"
                className="jg-cover-circle"
                aria-label="Cycle SI Proactivity"
                title="SI Proactivity"
                onClick={() => dispatchCoverAction('home-proactivity')}
              >
                <Bell size={17} strokeWidth={1.8} />
              </button>
              <button
                type="button"
                className="jg-cover-circle"
                aria-label="Toggle Droid Face"
                title="Toggle Droid Face"
                onClick={() => dispatchCoverAction('home-droid')}
              >
                <Bot size={17} strokeWidth={1.8} />
              </button>
              <button
                type="button"
                className="jg-cover-circle"
                aria-label="Personalities and Faces"
                title="Personalities & Faces"
                onClick={() => dispatchCoverAction('home-profiles')}
              >
                <SlidersHorizontal size={17} strokeWidth={1.8} />
              </button>
            </div>
            <button
              type="button"
              className="jg-cover-circle"
              aria-label="Open menu"
              title="Open menu"
              aria-expanded={drawerOpen}
              onClick={() => setDrawerOpen((d) => !d)}
            >
              <Menu size={17} strokeWidth={1.8} />
            </button>
          </>
        ) : (
          <>
            <div className="jg-cover-rail-stack">
              <button
                type="button"
                className="jg-cover-circle"
                aria-label="Back to Chat"
                title="Back to Chat"
                onClick={() => select('chat')}
              >
                <ChevronLeft size={17} strokeWidth={1.8} />
              </button>
              <button
                type="button"
                className="jg-cover-circle"
                aria-label="Search"
                title="Search"
                onClick={() => setSearchOpen(true)}
              >
                <Search size={17} strokeWidth={1.8} />
              </button>
            </div>
            <button
              type="button"
              className="jg-cover-circle"
              aria-label="Open menu"
              title="Open menu"
              aria-expanded={drawerOpen}
              onClick={() => setDrawerOpen((d) => !d)}
            >
              <Menu size={17} strokeWidth={1.8} />
            </button>
          </>
        )}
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
