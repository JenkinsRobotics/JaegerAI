// NexusUI app shell for React apps: the standard container and navigation bar (app-shell.css says where it comes from).
// Copy this folder into the app (AppShell.tsx, app-shell.css, icons.js); the app owns its copy. app-shell.js is the
// same shell for apps without React.
//
// The frame: a rail of category buttons down the whole left edge; a header strip; the page. A category's pages are
// in its panel, which floats beside the rail while its button is pointed at or pressed, and sits docked between the
// rail and the page when the header's left button says so. The brand widens the rail to show the categories' names.
//
//   <AppShell id="jaeger-ai" brand={{ name: 'Jaeger', suffix: 'AI', mark: '/mark.svg' }}
//     sections={[{ id: 'workspace', title: 'Workspace', items: [{ id: 'chat', label: 'Chat', icon: 'comment' }] }]}
//     current={page} onSelect={setPage} settings={{ id: 'settings', label: 'Settings', icon: 'settings' }}
//     profile={{ name: 'Jaeger', detail: 'Gateway · qwen3', connection: 'connected' }}
//     status={{ name: 'Jaeger AI', connection: 'connected', message: '', company: 'Jenkins Robotics' }}>
//     {the app's page, unchanged}
//   </AppShell>
import { useEffect, useRef, useState, type ReactNode, Fragment } from 'react';
import { useViewportSegments } from '@jaeger/ui-kit/useViewportSegments';
import { useVisualViewport } from '@jaeger/ui-kit/useVisualViewport';
import { ICONS } from './icons.js';
import './app-shell.css';

export type Connection = 'connected' | 'offline' | 'local' | 'waiting';
/** `hidden`: a page of the category that its panel does not list, because pressing the category itself opens it. */
export type ShellItem = { id: string; label: string; icon: string | ReactNode; badge?: number | string; href?: string; disabled?: boolean; pressed?: boolean; hidden?: boolean; searchText?: string; /** Rows with the same `group` sit under one caption that folds them away. */ group?: string; onSelect?: () => void };
/** A category: one button in the rail, and a panel of its own. `icon` is the button (its first item's icon when not
 *  given). `bottom` keeps it at the foot of the rail (settings). The panel lists `items`; `panel` adds the category's
 *  own content under them (a list of chats); it is handed `close`, to shut a floating panel, and whether it is floating. `controls` is the id of
 *  an element in that content the button opens, for assistive technology. */
/** A button at the foot of the rail that opens a small menu beside it (connection, the robot's avatar). `dot` shows a state on the icon. */
export type ShellMenu = { id: string; label: string; icon: string | ReactNode; dot?: Connection; content: (close: () => void) => ReactNode };
export type ShellSection = { searchable?: boolean; divider?: boolean;  id: string; title?: string; icon?: string | ReactNode; bottom?: boolean; items: ShellItem[];
  panel?: (close: () => void, floating: boolean) => ReactNode; controls?: string };
export type Brand = { name: string; suffix?: string; mark?: string | ReactNode };
export type Profile = { name: string; detail?: string; avatar?: string | ReactNode; connection?: Connection };
/** The strip across the top: on the left the button that docks the current category's panel beside the rail (or
 *  lets it float again), then toggles for the bottom tray and the app's right-hand panel, all on the right after a + ("new"). */
/** `newMenu`: the + opens this small menu under it instead of calling `onNew`. */
export type Header = { title?: ReactNode; onNew?: () => void; newMenu?: (close: () => void) => ReactNode; newLabel?: string; right?: { open: boolean; onToggle: () => void; label?: string }; bottom?: { open: boolean; onToggle: () => void; label?: string } };
export type Status = { name: string; connection?: Connection; message?: string; company?: string };

const remembered = (key: string, fallback: boolean) => { try { const v = localStorage.getItem(key); return v ? v === '1' : fallback; } catch { return fallback; } };
const remember = (key: string, on: boolean) => { try { localStorage.setItem(key, on ? '1' : '0'); } catch { /* a device preference only */ } };

export function Icon({ name }: { name: string | ReactNode }) {
  if (typeof name !== 'string') return <span className="nx-icon" aria-hidden="true">{name}</span>;
  return <span className="nx-icon" aria-hidden="true" dangerouslySetInnerHTML={{ __html: (ICONS as Record<string, string>)[name] ?? '' }} />;   // repository-owned SVG, never user data
}

export function Row({ item, current, onSelect }: { item: ShellItem; current?: boolean; onSelect?: (id: string) => void }) {
  const go = () => { item.onSelect ? item.onSelect() : onSelect?.(item.id); };
  const body = <><Icon name={item.icon} /><span className="nx-label">{item.label}</span>{item.badge !== undefined ? <span className="nx-badge">{item.badge}</span> : null}</>;
  const shared = { className: 'nx-row', title: item.label, 'aria-label': item.label, 'aria-current': current ? 'page' as const : undefined };
  return item.href && !item.disabled
    ? <a {...shared} href={item.href} target="_blank" rel="noreferrer">{body}</a>
    : <button {...shared} type="button" disabled={item.disabled} aria-pressed={item.pressed} onClick={go}>{body}</button>;
}

/** Rows in order, as runs that share a `group` ('' for rows with none). */
const grouped = (items: ShellItem[]) => items.reduce<[string, ShellItem[]][]>((runs, it) => {
  const last = runs[runs.length - 1];
  if (last && last[0] === (it.group ?? '')) last[1].push(it); else runs.push([it.group ?? '', [it]]);
  return runs; }, []);

const NEW = '+new';                       // the header's + menu, among the foot menus' ids
const MORE = '+more';                     // the compact bottom bar's overflow menu
const NARROW = '(max-width: 760px), (orientation: landscape) and (max-height: 500px)';      // too narrow/short to give a docked panel a column: it floats

export function AppShell({ id, brand, sections, current, onSelect, tools, settings, apps, menus, profile, status, header, tray, defaultDocked = true, categoryClick = 'navigate', children }: {
  /** Stable key: the rail's width and whether the panel is docked are remembered per app on this device. */
  id: string;
  brand: Brand;
  sections: ShellSection[];
  current?: string;
  onSelect?: (id: string) => void;
  /** Single buttons at the foot of the rail, above the bottom categories. */
  tools?: ShellItem[];
  settings?: ShellItem;
  apps?: ShellItem;
  /** Menus at the foot of the rail, under a divider. */
  menus?: ShellMenu[];
  profile?: Profile;
  status?: Status;
  header?: Header;
  /** The bottom tray: a pane under the page, shown while `header.bottom.open`. */
  tray?: ReactNode;
  /** Whether the panel starts docked the first time (a main window: yes; a small window: no). */
  defaultDocked?: boolean;
  /** Pressing a category: 'navigate' also opens its first page when the current page is not one of its own; 'panel' only shows its panel. */
  categoryClick?: 'navigate' | 'panel';
  children: ReactNode;
}) {
  const viewport = useVisualViewport({ syncToRoot: true });
  const segments = useViewportSegments({ syncToRoot: true });
  const [wide, setWide] = useState(() => remembered(`nx-shell-${id}-tray`, false));
  const [dockWanted, setDockWanted] = useState(() => remembered(`nx-shell-${id}-dock`, defaultDocked));
  const [narrow, setNarrow] = useState(() => typeof matchMedia === 'function' && matchMedia(NARROW).matches);
  useEffect(() => {
    if (typeof matchMedia !== 'function') return;
    const q = matchMedia(NARROW), on = () => setNarrow(q.matches);
    q.addEventListener('change', on); return () => q.removeEventListener('change', on);
  }, []);
  const docked = dockWanted && !narrow && segments.mode !== 'vertical';
  const home = sections.find(s => s.items.some(it => it.id === current))?.id ?? sections[0]?.id;
  const [active, setActive] = useState(home);            // the category whose panel is docked
  useEffect(() => { if (home) setActive(home); }, [home]);
  const [searches, setSearches] = useState<Record<string, string>>({});
  const [peek, setPeek] = useState<string | null>(null);  // the category whose panel is floating
  const [menu, setMenu] = useState<string | null>(null); // the foot menu that is open
  const [folded, setFolded] = useState<Record<string, boolean>>({});   // captions folded this visit; before that, as remembered
  const leaving = useRef<number | undefined>(undefined);
  const menuTrigger = useRef<HTMLButtonElement | null>(null);
  const hasPanelContent = (s: ShellSection | undefined) =>
    Boolean(s && (s.panel || s.searchable || s.items.some(it => !it.hidden)));
  const stay = () => window.clearTimeout(leaving.current);
  const close = () => { stay(); setPeek(null); };
  const peekIn = (section: string) => {
    stay();
    if (!docked && !narrow && !menu && hasPanelContent(sections.find(s => s.id === section))) setPeek(section);
  };
  const peekOut = () => { stay(); if (!narrow) leaving.current = window.setTimeout(() => setPeek(null), 400); };   // time to cross from the button to the panel
  useEffect(() => {                                       // a press anywhere else shuts a floating panel
    if (!peek && !menu) return;
    const away = (e: PointerEvent) => {
      const at = e.target as Element;
      if (!at.closest?.('.nx-fly, .nx-tray, .nx-head-panel-toggle')) close();
      if (!at.closest?.('.nx-pop, .nx-menus, .nx-head-btn, .nx-compact-more')) setMenu(null);
    };
    const key = (e: KeyboardEvent) => { if (e.key === 'Escape') {
      (menu ? menuTrigger.current : document.querySelector<HTMLButtonElement>('.nx-cat[aria-expanded="true"]'))?.focus();
      setMenu(null); setPeek(null);
    } };
    document.addEventListener('pointerdown', away); document.addEventListener('keydown', key);
    return () => { document.removeEventListener('pointerdown', away); document.removeEventListener('keydown', key); };
  }, [peek, menu]);
  const go = (it: ShellItem) => { it.onSelect ? it.onSelect() : onSelect?.(it.id); };
  const press = (s: ShellSection) => {
    setActive(s.id);
    if (!docked) { stay(); setPeek(hasPanelContent(s) ? s.id : null); }
    if (categoryClick === 'navigate' && s.items.length && !s.items.some(it => it.id === current)) go(s.items[0]);
  };
  const dock = () => { const next = !dockWanted; setDockWanted(next); remember(`nx-shell-${id}-dock`, next); if (next && peek) setActive(peek); close(); };
  const togglePanel = () => {
    if (!narrow) {
      dock();
      return;
    }
    stay();
    setPeek(open => open ? null : active ?? null);
  };
  const panelToggleLabel = narrow
    ? (peek ? 'Hide the left panel' : 'Show the left panel')
    : (dockWanted ? 'Let the panel float' : 'Dock the panel');
  const widen = () => { setWide(!wide); remember(`nx-shell-${id}-tray`, !wide); };

  const shown = docked ? active : peek;
  const cat = (s: ShellSection) => (<Fragment key={s.id}>
    {s.divider ? <span className="nx-sep" /> : null}
    <button type="button" className="nx-cat" title={wide && !narrow ? undefined : s.title ?? ''} aria-label={`${s.title ?? 'Navigation'} section`} aria-controls={s.controls}
      aria-expanded={shown === s.id} data-current={home === s.id ? '' : undefined}
      onMouseEnter={() => peekIn(s.id)} onMouseLeave={() => { if (!docked) peekOut(); }} onClick={() => press(s)}>
      <Icon name={s.icon ?? s.items[0]?.icon} /><span className="nx-label">{s.title}</span>
    </button></Fragment>);
  const single = (it: ShellItem) => (
    <button key={it.id} type="button" className="nx-cat" title={wide && !narrow ? undefined : it.label} aria-label={it.label} aria-current={it.id === current ? 'page' : undefined} disabled={it.disabled} onClick={() => go(it)}>
      <Icon name={it.icon} /><span className="nx-label">{it.label}</span>
    </button>);
  const panel = (s: ShellSection | undefined, floating: boolean) => s ? <>
    {s.title ? <div className="nx-panel-title">{s.title}</div> : null}
    {s.searchable ? <input className="nx-panel-search" type="search" aria-label="Search settings navigation" placeholder="Search settings" value={searches[s.id] || ""} onChange={e => setSearches({...searches, [s.id]:e.target.value})} /> : null}
    {grouped(s.items.filter(it => !it.hidden && (!s.searchable || `${it.label} ${it.group ?? ""} ${it.searchText ?? ""}`.toLowerCase().includes((searches[s.id] || "").toLowerCase())))).map(([group, items]) => {
      const key = `nx-shell-${id}-fold-${s.id}-${group}`, shut = group ? folded[key] ?? remembered(key, false) : false;
      return <div key={group || items[0].id} className="nx-section-items">
        {group ? <button type="button" className="nx-caption" aria-expanded={!shut} onClick={() => { setFolded({ ...folded, [key]: !shut }); remember(key, !shut); }}>
          <span>{group}</span><Icon name={shut ? 'chevron-right' : 'chevron-down'} /></button> : null}
        {shut ? null : items.map(it => <Row key={it.id} item={it} current={it.id === current} onSelect={() => { go(it); if (floating) close(); }} />)}
      </div>; })}
    {s.panel?.(close, floating)}
  </> : null;
  const mark = typeof brand.mark === 'string' ? <img src={brand.mark} alt="" /> : brand.mark;
  const avatar = typeof profile?.avatar === 'string' ? <img src={profile.avatar} alt="" /> : profile?.avatar ?? profile?.name.slice(0, 1);
  const lower = [...(tools ?? []), ...(settings ? [settings] : []), ...(apps ? [apps] : [])];
  return (
    <div
      className={`nx-app jg-shell-root${wide ? ' nx-wide' : ''}${docked ? ' nx-docked' : ''}${header ? ' nx-has-header' : ''}`}
      data-keyboard-open={viewport.isKeyboardOpen ? 'true' : 'false'}
      data-viewport-segments={segments.mode !== 'single' ? segments.mode : undefined}
    >
      <aside className={`nx-sidebar nx-tray jg-glass-chrome jg-glass-chrome--sidebar${wide ? '' : ' nx-collapsed'}`} aria-label={`${brand.name}${brand.suffix ? ` ${brand.suffix}` : ''} sections`}>
        <button type="button" className="nx-brand" aria-expanded={wide} title={wide ? 'Show icons only' : 'Show section names'}
          aria-label={wide ? 'Show icons only' : 'Show section names'} onClick={widen}>
          {mark ? <span className="nx-mark" aria-hidden="true">{mark}</span> : null}
          <span className="nx-wordmark"><b>{brand.name}</b>{brand.suffix ? <i>{brand.suffix}</i> : null}</span>
        </button>
        <nav className="nx-cats" aria-label="Sections">{sections.filter(s => !s.bottom).map(cat)}</nav>
        <span className="nx-tray-space" />
        <nav className="nx-cats nx-cats-lower" aria-label="More sections">{lower.map(single)}{sections.filter(s => s.bottom).map(cat)}</nav>
        <button
          type="button"
          className="nx-cat nx-compact-more"
          title="More sections"
          aria-label="More sections"
          aria-haspopup="dialog"
          aria-expanded={menu === MORE}
          onClick={e => { menuTrigger.current = e.currentTarget; close(); setMenu(menu === MORE ? null : MORE); }}
        >
          <span className="nx-icon" aria-hidden="true">⋯</span>
          <span className="nx-label">More</span>
        </button>
        {menus?.length ? <div className="nx-menus">{menus.map(m =>
          <button key={m.id} type="button" className="nx-cat" title={wide && !narrow ? undefined : m.label} aria-label={m.label} aria-haspopup="dialog" aria-expanded={menu === m.id}
            onClick={e => { menuTrigger.current = e.currentTarget; close(); setMenu(menu === m.id ? null : m.id); }}>
            <span className="nx-menu-icon"><Icon name={m.icon} />{m.dot ? <i className="nx-dot" data-connection={m.dot} /> : null}</span><span className="nx-label">{m.label}</span>
          </button>)}</div> : null}
        {profile ? <div className="nx-profile" title={`${profile.name}${profile.detail ? ` · ${profile.detail}` : ''}`}>
          <span className="nx-avatar" aria-hidden="true">{avatar}</span>
          <span className="nx-profile-text"><b>{profile.name}</b>{profile.detail ? <span>{profile.connection ? <i className="nx-dot" data-connection={profile.connection} /> : null}{profile.detail}</span> : null}</span>
        </div> : null}
      </aside>
      {header ? <header className="nx-header jg-glass-chrome jg-glass-chrome--bar pywebview-drag-region">
        <span className="nx-head-title">{header.title}</span>
        {header.onNew || header.newMenu ? <button type="button" className="nx-head-btn" title={header.newLabel ?? 'New'} aria-label={header.newLabel ?? 'New'} aria-expanded={header.newMenu ? menu === NEW : undefined}
          onClick={header.newMenu ? e => { menuTrigger.current = e.currentTarget; setMenu(menu === NEW ? null : NEW); } : header.onNew}><Icon name="plus" /></button> : null}
        <span className="nx-head-group">
        <button type="button" className="nx-head-btn nx-head-panel-toggle" title={panelToggleLabel} aria-label={panelToggleLabel}
          aria-expanded={narrow ? Boolean(peek) : undefined} aria-pressed={narrow ? undefined : dockWanted} onClick={togglePanel}><Icon name="sidebar-left" /></button>
        {header.bottom ? <button type="button" className="nx-head-btn" title={header.bottom.label ?? 'Show or hide the bottom panel'} aria-label={header.bottom.label ?? 'Show or hide the bottom panel'}
          aria-pressed={header.bottom.open} onClick={header.bottom.onToggle}><Icon name="panel-bottom" /></button> : null}
        {header.right ? <button type="button" className="nx-head-btn" title={header.right.label ?? 'Show or hide the side panel'} aria-label={header.right.label ?? 'Show or hide the side panel'}
          aria-pressed={header.right.open} onClick={header.right.onToggle}><Icon name="sidebar-right" /></button> : null}
        </span>
      </header> : null}
      {docked && hasPanelContent(sections.find(s => s.id === active)) ? <aside className="nx-dock jg-content-canvas" aria-label="Section pages">{panel(sections.find(s => s.id === active), false)}</aside> : null}
      {!docked && peek && hasPanelContent(sections.find(s => s.id === peek)) ? <div className="nx-fly jg-glass-chrome jg-glass-chrome--sheet" role="group" aria-label="Section pages" onMouseEnter={stay} onMouseLeave={() => { if (!narrow) peekOut(); }}>{panel(sections.find(s => s.id === peek), true)}</div> : null}
      {menus?.filter(m => m.id === menu).map(m => <div key={m.id} className="nx-pop jg-glass-chrome jg-glass-chrome--sheet" role="dialog" aria-label={m.label}>{m.content(() => setMenu(null))}</div>)}
      {header?.newMenu && menu === NEW ? <div className="nx-pop nx-pop-top jg-glass-chrome jg-glass-chrome--sheet" role="dialog" aria-label={header.newLabel ?? 'New'}>{header.newMenu(() => setMenu(null))}</div> : null}
      {menu === MORE ? (
        <div className="nx-pop nx-pop-compact jg-glass-chrome jg-glass-chrome--sheet" role="dialog" aria-label="All sections and controls">
          <div className="nx-pop-head">All sections</div>
          {sections.filter(s => !s.bottom).slice(3).map(s => (
            <button
              key={s.id}
              type="button"
              className="nx-row"
              aria-current={home === s.id ? 'page' : undefined}
              onClick={() => { setMenu(null); press(s); }}
            >
              <Icon name={s.icon ?? s.items[0]?.icon} />
              <span className="nx-label">{s.title}</span>
            </button>
          ))}
          {menus?.length ? <span className="nx-sep" /> : null}
          {menus?.map(m => (
            <button
              key={m.id}
              type="button"
              className="nx-row"
              onClick={e => {
                const more = e.currentTarget.closest('.nx-app')?.querySelector<HTMLButtonElement>('.nx-compact-more');
                if (more) menuTrigger.current = more;
                setMenu(m.id);
              }}
            >
              <span className="nx-menu-icon"><Icon name={m.icon} /></span>
              <span className="nx-label">{m.label}</span>
            </button>
          ))}
        </div>
      ) : null}
      <div
        className="jg-shell-hinge"
        aria-hidden="true"
        data-hinge-gap={segments.isDualSegment ? String(segments.hingeGap) : undefined}
      />
      <main className="nx-main jg-content-canvas">{children}</main>
      {tray && header?.bottom?.open ? <section className="nx-bottom jg-content-canvas" aria-label="Bottom tray">{tray}</section> : null}
      {status ? <footer className="nx-status" role="status">
        <i className="nx-dot" data-connection={status.connection ?? 'local'} /><span className="nx-status-name">{status.name}</span>
        <span className="nx-status-message">{status.message ?? ''}</span>
        {status.company ? <span className="nx-status-company">{status.company}</span> : null}
      </footer> : null}
    </div>
  );
}
