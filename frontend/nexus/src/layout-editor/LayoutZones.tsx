import { Shell, WorkspaceTool } from './Tools.tsx';
import { useEffect, useId, useLayoutEffect, useRef, useState, type ReactNode } from 'react';
import { createPortal } from 'react-dom';
import { Clock, Compass, FileText, Globe, LayoutGrid, Plus, ScrollText, Sparkles, SquareTerminal, X } from 'lucide-react';
import { PanelActions, View } from './PanelActions.tsx';
// Applies the layout on the chat page: the chat in the main zone, other panes in their zones.
import type { Gateway } from '../gateway/index.ts';
import { PANE_NAMES, visibleZones, type Layout, type PaneId, type ZoneId } from './layout.ts';

export type LayoutZonesProps = {
  chatToggle: number;
  reveal?: { path: string };
  layout: Layout;
  chat: ReactNode;
  overview?: ReactNode;

  logs: ReactNode;
  routines: ReactNode;
  worldview?: ReactNode;
  /** Address shown in the Browser pane, if any. */
  browserUrl: string | null;
  onLayouts: () => void;
  gateway: Gateway;
  sid: string | null;
  settings: () => void;
  change: (l: Layout) => void;
  onRemove: (zone: ZoneId) => void;
};

type RightTabId = 'overview' | Exclude<PaneId, 'chat'>;

const OVERVIEW_KEY = 'nexus.overview.open.v1';

const TAB_LABELS: Record<RightTabId, string> = {
  overview: 'Overview',
  files: 'Files',
  browser: 'Browser',
  terminal: 'Terminal',
  review: 'Review',
  worldview: 'Worldview',
  logs: 'Logs',
  routines: 'Routines',
};

const ADD_PANEL_ITEMS: RightTabId[] = ['files', 'browser', 'terminal', 'review', 'worldview', 'logs'];

function TabIcon({ id, size = 14 }: { id: RightTabId; size?: number }) {
  switch (id) {
    case 'overview': return <LayoutGrid size={size} aria-hidden="true" />;
    case 'files': return <FileText size={size} aria-hidden="true" />;
    case 'browser': return <Globe size={size} aria-hidden="true" />;
    case 'terminal': return <SquareTerminal size={size} aria-hidden="true" />;
    case 'review': return <Sparkles size={size} aria-hidden="true" />;
    case 'worldview': return <Compass size={size} aria-hidden="true" />;
    case 'logs': return <ScrollText size={size} aria-hidden="true" />;
    case 'routines': return <Clock size={size} aria-hidden="true" />;
  }
}

function AddPanelMenu({
  hasOverview,
  onPick,
}: {
  hasOverview: boolean;
  onPick: (id: RightTabId) => void;
}) {
  const [open, setOpen] = useState(false);
  const trigger = useRef<HTMLButtonElement>(null);
  const menu = useRef<HTMLDivElement>(null);
  const id = useId();

  function close() {
    setOpen(false);
    trigger.current?.focus({ preventScroll: true });
  }

  useLayoutEffect(() => {
    if (!open) return;
    const panel = menu.current!;
    const anchor = trigger.current!;
    function place() {
      const { right, top, bottom } = anchor.getBoundingClientRect();
      panel.style.left = `${Math.max(8, Math.min(innerWidth - 8, right) - panel.offsetWidth)}px`;
      const y = bottom + 8 + panel.offsetHeight <= innerHeight ? bottom + 8 : top - 8 - panel.offsetHeight;
      panel.style.top = `${Math.max(8, y)}px`;
    }
    place();
    panel.querySelector('button')?.focus({ preventScroll: true });
    window.addEventListener('resize', place);
    window.addEventListener('scroll', place, true);
    return () => {
      window.removeEventListener('resize', place);
      window.removeEventListener('scroll', place, true);
    };
  }, [open]);

  useEffect(() => {
    if (!open) return;
    const outside = (event: Event) => {
      const target = event.target as Node;
      if (!trigger.current?.contains(target) && !menu.current?.contains(target)) setOpen(false);
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); close(); return; }
      if (e.key === 'Tab') { close(); return; }
      if (!['ArrowDown', 'ArrowUp', 'Home', 'End'].includes(e.key)) return;
      e.preventDefault(); e.stopPropagation();
      const items = Array.from(menu.current!.querySelectorAll('button'));
      const i = items.indexOf(document.activeElement as HTMLButtonElement);
      const next = e.key === 'Home' ? 0 : e.key === 'End' ? items.length - 1 : (i + (e.key === 'ArrowDown' ? 1 : -1) + items.length) % items.length;
      items[next]?.focus();
    };
    document.addEventListener('pointerdown', outside, true);
    document.addEventListener('focusin', outside, true);
    document.addEventListener('keydown', onKey, true);
    return () => {
      document.removeEventListener('pointerdown', outside, true);
      document.removeEventListener('focusin', outside, true);
      document.removeEventListener('keydown', onKey, true);
    };
  }, [open]);

  const items: RightTabId[] = hasOverview ? ADD_PANEL_ITEMS : ['overview', ...ADD_PANEL_ITEMS];

  return (
    <>
      <button
        ref={trigger}
        type="button"
        className="nx-overview-tool-btn"
        aria-label="Open in this panel"
        title="Open in this panel"
        aria-haspopup="menu"
        aria-expanded={open}
        aria-controls={open ? id : undefined}
        onClick={() => setOpen((v) => !v)}
      >
        <Plus size={15} aria-hidden="true" />
      </button>
      {open && createPortal(
        <div ref={menu} id={id} className="nx-panel-add-menu" role="menu" aria-label="Open in this panel">
          <span className="nx-panel-add-heading">OPEN IN THIS PANEL</span>
          {items.map((item) => (
            <button
              key={item}
              type="button"
              role="menuitem"
              onClick={() => {
                setOpen(false);
                onPick(item);
              }}
            >
              <TabIcon id={item} size={15} />
              <span>{TAB_LABELS[item]}</span>
            </button>
          ))}
        </div>,
        document.body,
      )}
    </>
  );
}

export function LayoutZones({
  chatToggle,
  reveal,
  layout,
  chat,
  overview,
  logs,
  routines,
  worldview,
  browserUrl,
  onLayouts,
  onRemove,
  gateway,
  sid,
  settings,
  change,
}: LayoutZonesProps) {
  const [sessions, setHost] = useState<HTMLDivElement | null>(null);
  const [tab, select] = useState<'chat' | 'files' | 'review'>('chat');
  const [overviewOpen, setOverviewOpen] = useState<boolean>(() => {
    try { return window.localStorage.getItem(OVERVIEW_KEY) === 'true'; } catch { return false; }
  });
  const [extraTabs, setExtraTabs] = useState<RightTabId[]>([]);
  const [activeRightTab, setActiveRightTab] = useState<RightTabId>('overview');

  const persistOverview = (next: boolean) => {
    setOverviewOpen(next);
    try { window.localStorage.setItem(OVERVIEW_KEY, String(next)); } catch { /* ignore */ }
  };

  const grid = useRef<HTMLDivElement>(null);
  const [width, size] = useState(0);
  useEffect(() => {
    const ro = new ResizeObserver(([e]) => size(e.contentRect.width));
    ro.observe(grid.current!);
    return () => ro.disconnect();
  }, []);
  useEffect(() => select('chat'), [layout.template, layout.mode]);

  const shape = layout.mode === 'simple' ? 'simple' : layout.shape ?? layout.template;
  const zones = visibleZones(layout);
  const focus = shape === 'focus', quad = shape === 'quad';
  const pair = shape === 'default' || shape === 'basic';

  // Collect all panes assigned to the right panel into a single unified tabbed column (never squished side-by-side).
  const zoneRightPanes: RightTabId[] = [];
  if (zones.right && zones.right !== 'chat') zoneRightPanes.push(zones.right);
  if (pair && zones.bottom2 && zones.bottom2 !== 'chat' && !zoneRightPanes.includes(zones.bottom2)) {
    zoneRightPanes.push(zones.bottom2);
  }

  const rightTabs: RightTabId[] = [];
  if (overview && overviewOpen) rightTabs.push('overview');
  for (const p of zoneRightPanes) if (!rightTabs.includes(p)) rightTabs.push(p);
  for (const p of extraTabs) if (!rightTabs.includes(p)) rightTabs.push(p);

  const hasRightContent = rightTabs.length > 0;
  const narrow = width > 0 && width < 540;
  const showRight = hasRightContent && (width === 0 || width >= 600 || zoneRightPanes.length > 0);
  const currentRightTab: RightTabId = rightTabs.includes(activeRightTab) ? activeRightTab : (rightTabs[0] ?? 'overview');

  const wide = width >= (showRight ? 1000 : 860);
  const [folded, fold] = useState(false);
  const rail = wide && !folded;
  const toggleRail = () => { if (quad && tab === 'files') select('chat'); else fold((old) => !old); };
  const api = gateway.workspace;

  function update(next: Layout['zones']) {
    change({ ...layout, mode: 'advanced', shape: shape === 'simple' ? 'terminal-deck' : shape, zones: next });
  }

  function closeRightPanel() {
    persistOverview(false);
    setExtraTabs([]);
    if (zones.right || (pair && zones.bottom2)) {
      const next = { ...zones };
      delete next.right;
      if (pair) delete next.bottom2;
      update(next);
    }
  }

  function openRightTab(id: RightTabId) {
    if (id === 'overview') {
      persistOverview(true);
    } else if (!rightTabs.includes(id)) {
      setExtraTabs((prev) => (prev.includes(id) ? prev : [...prev, id]));
    }
    setActiveRightTab(id);
  }

  function closeRightTab(id: RightTabId) {
    if (id === 'overview') {
      persistOverview(false);
    } else {
      setExtraTabs((prev) => prev.filter((item) => item !== id));
      if (zones.right === id) onRemove('right');
      else if (pair && zones.bottom2 === id) onRemove('bottom2');
    }
    if (currentRightTab === id) {
      const remaining = rightTabs.filter((item) => item !== id);
      setActiveRightTab(remaining[0] ?? 'overview');
    }
  }

  const toggleOverview = () => {
    if (showRight) {
      closeRightPanel();
    } else {
      persistOverview(true);
      setActiveRightTab('overview');
    }
  };

  function terminal() {
    const location = Object.keys(zones).find((k) => zones[k as ZoneId] === 'terminal') as ZoneId | undefined;
    if (location) onRemove(location);
    else if (!zones.bottom || !zones.bottom2 || !zones.right) update({ ...zones, [!zones.bottom ? 'bottom' : !zones.bottom2 ? 'bottom2' : 'right']: 'terminal' });
    else update({ ...zones, bottom: 'terminal' });
  }

  function toggleWorldview() {
    if (rightTabs.includes('worldview')) {
      closeRightTab('worldview');
      return;
    }
    openRightTab('worldview');
  }

  function sidebar() {
    if (focus || quad) { select(tab === 'chat' ? 'files' : 'chat'); return; }
    toggleOverview();
  }

  useEffect(() => {
    if (!reveal) return;
    if (focus || quad) {
      select('files');
    } else {
      openRightTab('files');
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [reveal]);

  const bottomZones = (['bottom', 'bottom2'] as const).filter((z) => {
    if (z === 'bottom2' && pair) return false;
    return !!zones[z];
  });
  const hasBottom = bottomZones.length > 0;
  const side = showRight && !narrow;
  const stacked = showRight && narrow;
  const rows = hasBottom ? (shape === 'default' && side ? '1.6fr 1fr' : '3fr 1fr') : '1fr';
  const railW = rail ? (side ? 'clamp(248px, 21%, 300px)' : quad ? 'clamp(260px, 25%, 340px)' : 'clamp(280px, 39%, 340px)') : '0px';
  const rightW = side
    ? (currentRightTab === 'worldview' ? 'clamp(380px, 40%, 560px)' : 'clamp(340px, 34%, 460px)')
    : '0px';
  const columns = `${railW} minmax(0, 1fr) ${rightW}`;
  const area = (column: string, row: string) => ({
    gridColumn: column,
    gridRow: row,
    minHeight: 0,
    minWidth: 0,
    marginLeft: '0px',
    marginRight: '0px',
    height: 'auto',
    alignSelf: 'stretch',
  });

  function bottomPosition() {
    if (shape === 'default' && side) return area('3/4', '2');
    return area(shape === 'basic' || focus ? (side ? '2/3' : '2/4') : '1/4', '-2/-1');
  }

  const tool = (review: boolean) => api ? <WorkspaceTool reveal={review ? undefined : reveal} api={api} sid={sid} review={review} /> : null;
  const tabs = (review: boolean) => (
    <div className="nx-tabs">
      {(['chat', 'files', 'review'] as const).map((t) =>
        t === 'review' && !review ? null : <button key={t} aria-pressed={tab === t} onClick={() => select(t)}>{PANE_NAMES[t]}</button>,
      )}
    </div>
  );
  const inMain = focus || (quad && !rail);

  function renderPaneBody(pane: RightTabId) {
    if (pane === 'overview') return overview ?? null;
    if (pane === 'terminal' && api) return <Shell api={api} key={sid} sid={sid} />;
    if (pane === 'files' || pane === 'review') return tool(pane === 'review');
    if (pane === 'worldview') return worldview ?? <p className="nx-zone-empty">Worldview extension unavailable.</p>;
    if (pane === 'logs') return logs;
    if (pane === 'routines') return routines;
    if (pane === 'browser' && browserUrl) return <iframe src={browserUrl} title="Browser" sandbox="allow-scripts allow-same-origin allow-forms" />;
    return <p className="nx-zone-empty">{pane === 'browser' ? 'No page opened. Open a link from a chat to show it here.' : ''}</p>;
  }

  return (
    <View.Provider
      value={{
        rail: rail && !(quad && tab === 'files'),
        wide,
        toggleRail,
        toggleOverview,
        toggleWorldview,
        worldviewOpen: rightTabs.includes('worldview') || Object.values(zones).includes('worldview'),
        overviewOpen: showRight,
        chatToggle,
        sideOpen: focus || quad ? tab !== 'chat' : showRight,
        terminalOpen: rightTabs.includes('terminal') || Object.values(zones).includes('terminal'),
        sidebar,
        terminal,
        settings,
        layouts: onLayouts,
        sessions,
      }}
    >
      <div
        ref={grid}
        className="nx-layout"
        data-mode={layout.mode}
        data-template={shape}
        data-rail={rail}
        data-overview={showRight || undefined}
        style={{
          gap: 0,
          gridTemplateColumns: stacked ? 'minmax(0, 1fr)' : columns,
          gridTemplateRows: stacked ? '3fr 1.6fr' + (hasBottom ? ' 1fr' : '') : rows,
        }}
      >
        <div className="nx-session-column" style={{ ...area('1/2', pair || focus ? '1/-1' : '1'), display: rail ? 'flex' : 'none' }}>
          {quad && tabs(false)}
          <div ref={setHost} className="nx-chat nx-session-host" style={{ display: quad && tab === 'files' ? 'none' : 'flex' }} />
          {quad && tab === 'files' && tool(false)}
        </div>

        <div
          className="nx-zone nx-zone-main"
          data-zone="main"
          style={area(stacked ? '1/2' : side ? '2/3' : '2/4', (shape === 'default' && side) || !hasBottom ? '1/-1' : '1')}
        >
          {inMain && <div className="nx-tool-tabs">{tabs(focus)}{tab !== 'chat' && <PanelActions />}</div>}
          <div className="nx-live-chat" hidden={inMain && tab !== 'chat'}>{chat}</div>
          {inMain && tab !== 'chat' && tool(tab === 'review')}
        </div>

        {showRight && (
          <div
            className="nx-zone nx-dock nx-dock-overview"
            data-zone="right"
            data-pane={currentRightTab}
            style={area(stacked ? '1/2' : '3/4', stacked ? '2' : shape === 'default' && hasBottom ? '1' : '1/-1')}
          >
            <header className="nx-overview-bar">
              <div className="nx-right-tabs" role="tablist" aria-label="Side panel tabs">
                {rightTabs.map((item) => {
                  const selected = currentRightTab === item;
                  const closable = rightTabs.length > 1 || item !== 'overview';
                  return (
                    <div key={item} className="nx-right-tab" data-selected={selected || undefined}>
                      <button
                        type="button"
                        role="tab"
                        aria-selected={selected}
                        className="nx-right-tab-btn"
                        onClick={() => setActiveRightTab(item)}
                      >
                        <TabIcon id={item} size={14} />
                        <span>{TAB_LABELS[item]}</span>
                      </button>
                      {closable && (
                        <button
                          type="button"
                          className="nx-right-tab-close"
                          aria-label={`Close ${TAB_LABELS[item]} tab`}
                          onClick={() => closeRightTab(item)}
                        >
                          <X size={12} aria-hidden="true" />
                        </button>
                      )}
                    </div>
                  );
                })}
              </div>
              <div className="nx-overview-bar-tools">
                <AddPanelMenu hasOverview={rightTabs.includes('overview') || !overview} onPick={openRightTab} />
                <PanelActions label="More panel actions" />
              </div>
            </header>
            <div className="nx-zone-body">
              {renderPaneBody(currentRightTab)}
            </div>
          </div>
        )}

        {bottomZones.map((zone) => {
          const pane = zones[zone];
          if (!pane || pane === 'chat') return null;
          const split = !pair && zones.bottom && zones.bottom2;
          const style = stacked ? area('1/2', '3') : bottomPosition();
          if (split && !stacked) Object.assign(style, zone === 'bottom' ? { marginRight: '41.667%' } : { marginLeft: '58.333%' });
          return (
            <div className="nx-zone nx-dock" style={style} key={zone} data-zone={zone} data-pane={pane}>
              <div className="nx-zone-head">
                <span>{PANE_NAMES[pane]}</span>
                <PanelActions label="More panel actions" />
                <button type="button" aria-label={`Close ${PANE_NAMES[pane]} pane`} onClick={() => onRemove(zone)}>×</button>
              </div>
              <div className="nx-zone-body">
                {renderPaneBody(pane)}
              </div>
            </div>
          );
        })}
      </div>
    </View.Provider>
  );
}

/** Render real session events, never message content, tool arguments, or a pretend terminal. */
export function EventLog({ gateway }: { gateway: Gateway }) {
  const [entries, setEntries] = useState<string[]>([]);
  useEffect(() => gateway.onEvent((event) => {
    if (event.type === 'message.delta' || event.type === 'history') return;
    const detail = 'state' in event ? event.state : 'tool' in event ? event.tool : '';
    const entry = `${new Date().toLocaleTimeString()}  ${event.type} ${detail}`;
    setEntries((old) => [entry, ...old].slice(0, 100));
  }), [gateway]);
  return <div className="nx-events">{entries.length ? entries.map((line, i) => <div key={i}>{line}</div>) : 'Waiting for chat activity…'}</div>;
}
