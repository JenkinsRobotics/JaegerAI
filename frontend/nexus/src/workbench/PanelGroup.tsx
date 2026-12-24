import { useEffect, useId, useLayoutEffect, useRef, useState, type DragEvent, type ReactNode } from 'react';
import { createPortal } from 'react-dom';
import {
  Briefcase,
  Building2,
  Clock,
  Compass,
  FileText,
  Globe,
  Laptop,
  LayoutGrid,
  MessageSquare,
  Plus,
  ScrollText,
  Sparkles,
  SquareTerminal,
  User,
  X,
} from 'lucide-react';
import { ADD_MENU_PANELS, PANEL_BY_ID, isValidPanelId, type PanelId } from '../registry/panels.ts';
import { ErrorBoundary } from '../shell/ErrorBoundary.tsx';
import { PanelActions } from '../layout-editor/PanelActions.tsx';
import type { DropZone, PanelInstance, WorkbenchGroupNode } from './model.ts';

export const TAB_DRAG_MIME = 'application/x-jaeger-workbench-tab';

export function PanelGlyph({ id, size = 14 }: { id: string; size?: number }) {
  switch (id) {
    case 'chat': return <MessageSquare size={size} aria-hidden="true" />;
    case 'overview': return <LayoutGrid size={size} aria-hidden="true" />;
    case 'files': return <FileText size={size} aria-hidden="true" />;
    case 'browser': return <Globe size={size} aria-hidden="true" />;
    case 'terminal': return <SquareTerminal size={size} aria-hidden="true" />;
    case 'review': return <Sparkles size={size} aria-hidden="true" />;
    case 'logs': return <ScrollText size={size} aria-hidden="true" />;
    case 'routines': return <Clock size={size} aria-hidden="true" />;
    case 'worldview': return <Compass size={size} aria-hidden="true" />;
    case 'avatar': return <User size={size} aria-hidden="true" />;
    case 'office': return <Building2 size={size} aria-hidden="true" />;
    case 'work': return <Briefcase size={size} aria-hidden="true" />;
    case 'machine': return <Laptop size={size} aria-hidden="true" />;
    default: return <LayoutGrid size={size} aria-hidden="true" />;
  }
}

function AddPanelPopover({
  existingPanels,
  onOpenPanel,
  onSplitPanel,
}: {
  existingPanels: Set<string>;
  onOpenPanel: (panelId: PanelId) => void;
  onSplitPanel: (panelId: PanelId, direction: 'horizontal' | 'vertical') => void;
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

  const core = ADD_MENU_PANELS.filter((p) => p.category === 'core' && (p.id !== 'overview' || !existingPanels.has('overview')));
  const extra = ADD_MENU_PANELS.filter((p) => p.category !== 'core');

  return (
    <>
      <button
        ref={trigger}
        type="button"
        className="jg-wb-tool-btn"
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
        <div ref={menu} id={id} className="jg-wb-add-menu" role="menu" aria-label="Open in this panel">
          <span className="jg-wb-add-heading">OPEN IN THIS PANEL</span>
          {core.map((p) => (
            <button
              key={p.id}
              type="button"
              role="menuitem"
              onClick={() => { setOpen(false); onOpenPanel(p.id); }}
            >
              <PanelGlyph id={p.id} size={15} />
              <span>{p.label}</span>
            </button>
          ))}
          <hr />
          <span className="jg-wb-add-heading">JAEGER EXTENSIONS</span>
          {extra.map((p) => (
            <button
              key={p.id}
              type="button"
              role="menuitem"
              onClick={() => { setOpen(false); onOpenPanel(p.id); }}
            >
              <PanelGlyph id={p.id} size={15} />
              <span>{p.label}</span>
            </button>
          ))}
          <hr />
          <span className="jg-wb-add-heading">SPLIT GROUP</span>
          <button
            type="button"
            role="menuitem"
            onClick={() => { setOpen(false); onSplitPanel('files', 'horizontal'); }}
          >
            <PanelGlyph id="files" size={15} />
            <span>Split Right (Files)</span>
          </button>
          <button
            type="button"
            role="menuitem"
            onClick={() => { setOpen(false); onSplitPanel('terminal', 'vertical'); }}
          >
            <PanelGlyph id="terminal" size={15} />
            <span>Split Down (Terminal)</span>
          </button>
        </div>,
        document.body,
      )}
    </>
  );
}

type Props = {
  group: WorkbenchGroupNode;
  isPrimary: boolean;
  renderPanel: (panel: PanelInstance) => ReactNode;
  onSelectTab: (groupId: string, instanceId: string) => void;
  onCloseTab: (groupId: string, instanceId: string) => void;
  onOpenPanel: (groupId: string, panelId: PanelId) => void;
  onSplitPanel: (groupId: string, panelId: PanelId, direction: 'horizontal' | 'vertical') => void;
  onReorderTab: (groupId: string, fromIndex: number, toIndex: number) => void;
  onMoveTab: (srcGroupId: string, instanceId: string, dstGroupId: string, zone: DropZone) => void;
  onExtensionError?: (panelId: string, message: string) => void;
};

/**
 * Renders one tabbed PanelGroup inside the recursive Workbench tree.
 * Keeps mounted panel instances hidden (never unmounted) when switching tabs inside a group,
 * so live Terminal PTYs, VRM stages, and scroll positions are preserved cleanly.
 */
export function PanelGroup({
  group,
  isPrimary,
  renderPanel,
  onSelectTab,
  onCloseTab,
  onOpenPanel,
  onSplitPanel,
  onReorderTab,
  onMoveTab,
  onExtensionError,
}: Props) {
  const [dropZone, setDropZone] = useState<DropZone | null>(null);
  const hostRef = useRef<HTMLDivElement>(null);

  const onlyChat = isPrimary && group.tabs.length === 1 && group.tabs[0]?.panelId === 'chat';
  const existingPanels = new Set(group.tabs.map((t) => t.panelId));

  function computeDropZone(e: DragEvent<HTMLDivElement>): DropZone {
    const rect = hostRef.current?.getBoundingClientRect();
    if (!rect || rect.width === 0 || rect.height === 0) return 'center';
    const rx = (e.clientX - rect.left) / rect.width;
    const ry = (e.clientY - rect.top) / rect.height;
    if (rx < 0.22) return 'left';
    if (rx > 0.78) return 'right';
    if (ry < 0.22) return 'top';
    if (ry > 0.78) return 'bottom';
    return 'center';
  }

  function handleDragOver(e: DragEvent<HTMLDivElement>) {
    if (!e.dataTransfer.types.includes(TAB_DRAG_MIME)) return;
    e.preventDefault();
    e.dataTransfer.dropEffect = 'move';
    setDropZone(computeDropZone(e));
  }

  function handleDrop(e: DragEvent<HTMLDivElement>) {
    const raw = e.dataTransfer.getData(TAB_DRAG_MIME);
    setDropZone(null);
    if (!raw) return;
    e.preventDefault();
    try {
      const payload = JSON.parse(raw) as { groupId: string; instanceId: string; index: number };
      const zone = computeDropZone(e);
      if (payload.groupId === group.id && zone === 'center') return;
      onMoveTab(payload.groupId, payload.instanceId, group.id, zone);
    } catch { /* ignore malformed drag payload */ }
  }

  return (
    <section
      ref={hostRef}
      className="jg-wb-group"
      data-group-id={group.id}
      data-primary={isPrimary || undefined}
      onDragOver={handleDragOver}
      onDragLeave={(e) => {
        if (!hostRef.current?.contains(e.relatedTarget as Node | null)) setDropZone(null);
      }}
      onDrop={handleDrop}
    >
      {!onlyChat && (
        <header className="jg-wb-group-bar">
          <div className="jg-wb-tabs" role="tablist" aria-label="Panel tabs">
            {group.tabs.map((tab, index) => {
              const active = tab.instanceId === group.activeTabId;
              const label = isValidPanelId(tab.panelId) ? PANEL_BY_ID[tab.panelId].label : tab.panelId;
              const canClose = tab.panelId !== 'chat';
              return (
                <div
                  key={tab.instanceId}
                  role="presentation"
                  className="jg-wb-tab"
                  data-active={active || undefined}
                  draggable
                  onDragStart={(e) => {
                    e.dataTransfer.setData(
                      TAB_DRAG_MIME,
                      JSON.stringify({ groupId: group.id, instanceId: tab.instanceId, index }),
                    );
                    e.dataTransfer.effectAllowed = 'move';
                  }}
                  onDragOver={(e) => {
                    if (!e.dataTransfer.types.includes(TAB_DRAG_MIME)) return;
                    e.preventDefault();
                    e.stopPropagation();
                    if (dropZone !== null) setDropZone(null);
                  }}
                  onDrop={(e) => {
                    const raw = e.dataTransfer.getData(TAB_DRAG_MIME);
                    if (!raw) return;
                    e.preventDefault();
                    e.stopPropagation();
                    setDropZone(null);
                    try {
                      const payload = JSON.parse(raw) as { groupId: string; instanceId: string; index: number };
                      if (payload.groupId === group.id) {
                        onReorderTab(group.id, payload.index, index);
                      } else {
                        onMoveTab(payload.groupId, payload.instanceId, group.id, 'center');
                      }
                    } catch { /* ignore */ }
                  }}
                >
                  <button
                    type="button"
                    role="tab"
                    tabIndex={active ? 0 : -1}
                    aria-selected={active}
                    className="jg-wb-tab-btn"
                    onClick={() => onSelectTab(group.id, tab.instanceId)}
                    onKeyDown={(e) => {
                      if (!['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(e.key)) return;
                      e.preventDefault();
                      const nextIdx =
                        e.key === 'Home' ? 0
                        : e.key === 'End' ? group.tabs.length - 1
                        : (index + (e.key === 'ArrowRight' ? 1 : -1) + group.tabs.length) % group.tabs.length;
                      const nextTab = group.tabs[nextIdx];
                      if (nextTab) onSelectTab(group.id, nextTab.instanceId);
                    }}
                  >
                    <PanelGlyph id={tab.panelId} size={14} />
                    <span>{label}</span>
                  </button>
                  {canClose && (
                    <button
                      type="button"
                      tabIndex={-1}
                      className="jg-wb-tab-close"
                      aria-label={`Close ${label} tab`}
                      onClick={() => onCloseTab(group.id, tab.instanceId)}
                    >
                      <X size={12} aria-hidden="true" />
                    </button>
                  )}
                </div>
              );
            })}
          </div>
          <div className="jg-wb-bar-tools">
            <AddPanelPopover
              existingPanels={existingPanels}
              onOpenPanel={(panelId) => onOpenPanel(group.id, panelId)}
              onSplitPanel={(panelId, dir) => onSplitPanel(group.id, panelId, dir)}
            />
            <PanelActions label="More panel actions" />
          </div>
        </header>
      )}
      <div className="jg-wb-group-body">
        {group.tabs.map((tab) => {
          const active = tab.instanceId === group.activeTabId;
          const label = isValidPanelId(tab.panelId) ? PANEL_BY_ID[tab.panelId].label : tab.panelId;
          return (
            <div key={tab.instanceId} className="jg-wb-panel-slot" data-panel={tab.panelId} hidden={!active}>
              <ErrorBoundary
                scope={`${label} panel`}
                onError={(err) => onExtensionError?.(tab.panelId, err.message)}
              >
                {tab.unavailable ? (
                  <div className="jg-wb-unavailable">
                    <strong>{label} is currently unavailable</strong>
                    <p>This saved panel extension is disabled or not installed. Its layout slot has been preserved so it restores automatically when re-enabled.</p>
                  </div>
                ) : (
                  renderPanel(tab)
                )}
              </ErrorBoundary>
            </div>
          );
        })}
        {dropZone && <div className="jg-wb-drop-overlay" data-zone={dropZone} aria-hidden="true" />}
      </div>
    </section>
  );
}
