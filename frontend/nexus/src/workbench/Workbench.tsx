import './pane-layout.css';
import { SupervisedView } from '../browser/SupervisedView.tsx';
import { useEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import { createPortal } from 'react-dom';
import type { Gateway } from '../gateway/index.ts';
import type { PanelId } from '../registry/panels.ts';
import { PanelActions, View } from '../layout-editor/PanelActions.tsx';
import { Shell, WorkspaceTool } from '../layout-editor/Tools.tsx';
import { useWindowChoice } from '../ui/windowChoice.ts';
import { canDockRoster, SPLIT_CHAT_MIN } from './responsive.ts';
import { PanelGroup } from './PanelGroup.tsx';
import { SplitHandle } from './SplitHandle.tsx';
import {
  closeTab,
  containsPanel,
  findGroupWithPanel,
  listGroups,
  moveTabToGroup,
  openPanelInGroup,
  openPanelInSideGroup,
  reorderTabInGroup,
  resizeSplit,
  resolveResponsiveTree,
  selectTab,
  splitGroupWithPanel,
  toggleRightPanel,
  toggleTerminalPanel,
  type DropZone,
  type PanelInstance,
  type WorkbenchNode,
  type WorkbenchState,
} from './model.ts';

export type WorkbenchProps = {
  state: WorkbenchState;
  onChange: (next: WorkbenchState) => void;
  onOpenLayouts: () => void;
  onOpenSettings: () => void;
  chatToggle: number;
  reveal?: { path: string; seq?: number };
  onRevealPath?: (path: string) => void;
  onRevealConsumed?: () => void;
  gateway: Gateway;
  sid: string | null;
  browserUrl: string | null;
  browserRequestSeq?: number;
  onBrowserHandled?: (seq:number) => void;
  // Registered panel contents
  chat: ReactNode;
  overview?: ReactNode;
  logs: ReactNode;
  routines: ReactNode;
  worldview?: ReactNode;
  avatar?: ReactNode;
  office?: ReactNode;
  work?: ReactNode;
  machine?: ReactNode;
  onExtensionError?: (panelId: string, message: string) => void;
};

/**
 * Stable DOM host slot that attaches the persistent chatPortalEl so switching
 * Simple <-> Advanced or splitting/unsplitting the recursive tree NEVER unmounts ChatModule.
 */
function ChatPortalSlot({ portalEl }: { portalEl: HTMLDivElement }) {
  const hostRef = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const host = hostRef.current;
    if (!host) return;
    host.appendChild(portalEl);
    return () => {
      if (portalEl.parentNode === host) host.removeChild(portalEl);
    };
  }, [portalEl]);
  return <div ref={hostRef} className="nx-live-chat-host" />;
}

function RecursiveNode({
  node,
  renderPanel,
  onSelectTab,
  onCloseTab,
  onOpenPanel,
  onSplitPanel,
  onReorderTab,
  onMoveTab,
  onResizeSplit,
  onExtensionError,
}: {
  node: WorkbenchNode;
  renderPanel: (panel: PanelInstance) => ReactNode;
  onSelectTab: (groupId: string, instanceId: string) => void;
  onCloseTab: (groupId: string, instanceId: string) => void;
  onOpenPanel: (groupId: string, panelId: PanelId) => void;
  onSplitPanel: (groupId: string, panelId: PanelId, direction: 'horizontal' | 'vertical') => void;
  onReorderTab: (groupId: string, fromIndex: number, toIndex: number) => void;
  onMoveTab: (srcGroupId: string, instanceId: string, dstGroupId: string, zone: DropZone) => void;
  onResizeSplit: (splitId: string, ratio: number) => void;
  onExtensionError?: (panelId: string, message: string) => void;
}) {
  const splitRef = useRef<HTMLDivElement>(null);

  if (node.kind === 'group') {
    const isPrimary = node.tabs.some((t) => t.panelId === 'chat');
    return (
      <PanelGroup
        group={node}
        isPrimary={isPrimary}
        renderPanel={renderPanel}
        onSelectTab={onSelectTab}
        onCloseTab={onCloseTab}
        onOpenPanel={onOpenPanel}
        onSplitPanel={onSplitPanel}
        onReorderTab={onReorderTab}
        onMoveTab={onMoveTab}
        onExtensionError={onExtensionError}
      />
    );
  }

  const firstPct = `${(node.ratio * 100).toFixed(3)}%`;
  const secondPct = `${((1 - node.ratio) * 100).toFixed(3)}%`;

  return (
    <div ref={splitRef} className="jg-wb-split" data-direction={node.direction} data-split-id={node.id}>
      <div className="jg-wb-branch" style={{ flexBasis: firstPct, flexGrow: 0, flexShrink: 0 }}>
        <RecursiveNode
          node={node.first}
          renderPanel={renderPanel}
          onSelectTab={onSelectTab}
          onCloseTab={onCloseTab}
          onOpenPanel={onOpenPanel}
          onSplitPanel={onSplitPanel}
          onReorderTab={onReorderTab}
          onMoveTab={onMoveTab}
          onResizeSplit={onResizeSplit}
          onExtensionError={onExtensionError}
        />
      </div>
      <SplitHandle
        splitId={node.id}
        direction={node.direction}
        ratio={node.ratio}
        containerRef={splitRef}
        onResize={onResizeSplit}
        onResetRatio={(id) => onResizeSplit(id, 0.5)}
      />
      <div className="jg-wb-branch" style={{ flexBasis: secondPct, flexGrow: 1, flexShrink: 1 }}>
        <RecursiveNode
          node={node.second}
          renderPanel={renderPanel}
          onSelectTab={onSelectTab}
          onCloseTab={onCloseTab}
          onOpenPanel={onOpenPanel}
          onSplitPanel={onSplitPanel}
          onReorderTab={onReorderTab}
          onMoveTab={onMoveTab}
          onResizeSplit={onResizeSplit}
          onExtensionError={onExtensionError}
        />
      </div>
    </div>
  );
}

export function Workbench({
  state,
  onChange,
  onOpenLayouts,
  onOpenSettings,
  chatToggle,
  reveal,
  onRevealPath,
  onRevealConsumed,
  gateway,
  sid,
  browserUrl, browserRequestSeq, onBrowserHandled,
  chat,
  overview,
  logs,
  routines,
  worldview,
  avatar,
  office,
  work,
  machine,
  onExtensionError,
}: WorkbenchProps) {
  const rootRef = useRef<HTMLDivElement>(null);
  const stateRef = useRef(state);
  stateRef.current = state;

  const [sessionsHost, setSessionsHost] = useState<HTMLDivElement | null>(null);
  const canvasRef = useRef<HTMLDivElement>(null);
  const [canvasWidth, setCanvasWidth] = useState(0);
  const [dims, setDims] = useState({ width: 0, height: 0 });
  const [rail, selectRail] = useWindowChoice('chatList', ['open', 'closed'] as const, 'open');
  const [splitChoice, setSplit] = useWindowChoice('chatSplit', ['open', 'closed'] as const, 'closed');
  const splitOpen = splitChoice === 'open';
  const [splitEntry, setSplitEntry] = useState<WorkbenchState | null>(() => splitOpen ? state : null);
  function setSplitOpen(open: boolean) {
    setSplitEntry(open ? stateRef.current : null);
    setSplit(open ? 'open' : 'closed');
  }
  const [responsiveRatio, setResponsiveRatio] = useState<number | undefined>(undefined);

  // Preserve the supervised view across responsive tree projections, just like chat.
  const browserPortal = useMemo(() => {
    const el = document.createElement('div');
    el.className = 'jg-watch-host';
    return el;
  }, []);

  // Persistent DOM container for ChatModule so tree shape changes NEVER unmount ChatModule.
  const chatPortalEl = useMemo(() => {
    const el = document.createElement('div');
    el.className = 'nx-live-chat';
    return el;
  }, []);

  useEffect(() => {
    const el = rootRef.current;
    if (!el) return;
    const ro = new ResizeObserver(([entry]) => {
      if (!entry.contentRect.width || !entry.contentRect.height) return;
      setDims({ width: entry.contentRect.width, height: entry.contentRect.height });
    });
    ro.observe(el);
    const canvas = new ResizeObserver(([entry]) => { if (entry.contentRect.width) setCanvasWidth(entry.contentRect.width); });
    if (canvasRef.current) canvas.observe(canvasRef.current);
    return () => { ro.disconnect(); canvas.disconnect(); };
  }, []);

  // Reveal workspace file path cleanly once and mark consumed so returning to Chat never re-fires it.
  useEffect(() => {
    if (!reveal?.path) return;
    onChange(openPanelInSideGroup(stateRef.current, 'files'));
    onRevealConsumed?.();
  }, [reveal?.path, reveal?.seq, onChange, onRevealConsumed]);

  // Temporary split constraints must not overwrite the saved desktop layout.
  const canSplit = dims.width >= SPLIT_CHAT_MIN && dims.height >= 460;
  const split = splitOpen && canSplit;
  const projected = resolveResponsiveTree(state, canvasWidth, dims.height, responsiveRatio, split);
  const tucked = split && splitEntry === state && projected.id === 'split-responsive-drawer';
  const effectiveTree = tucked && projected.kind === 'split' ? projected.first : projected;
  const drawer = effectiveTree.kind === 'split' && effectiveTree.id === 'split-responsive-drawer';
  useEffect(() => {
    const chatBranch = canvasRef.current?.querySelector<HTMLElement>(':scope > .jg-wb-split > .jg-wb-branch');
    if (!drawer || !chatBranch) return;
    chatBranch.inert = true;
    return () => { chatBranch.inert = false; };
  }, [drawer]);
  const effectiveGroups = listGroups(effectiveTree);
  const sideOpen = state.mode === 'advanced' && effectiveGroups.length > 1;
  const wide = dims.width === 0 || canDockRoster(dims.width, state.mode === 'advanced' && listGroups(state.root).length > 1, split);
  const railVisible = wide && rail === 'open';
  const api = gateway.workspace;

  const toggleRail = () => selectRail(rail === 'open' ? 'closed' : 'open');
  const handleToggleRight = () => {
    if (tucked) setSplitEntry(null);
    else if (split && drawer) setSplitEntry(stateRef.current);
    else onChange(toggleRightPanel(stateRef.current));
  };
  const handleToggleTerminal = () => onChange(toggleTerminalPanel(stateRef.current));
  const handleToggleWorldview = () => {
    const cur = stateRef.current;
    const existing = findGroupWithPanel(cur.root, 'worldview');
    if (existing && cur.mode === 'advanced') {
      const inst = existing.tabs.find((t) => t.panelId === 'worldview')!;
      onChange(closeTab(cur, existing.id, inst.instanceId));
    } else {
      onChange(openPanelInSideGroup(cur, 'worldview'));
    }
  };

  const handleOpenSidePanel = (panelId: PanelId, revealPath?: string) => {
    onChange(openPanelInSideGroup(stateRef.current, panelId));
    if (revealPath && panelId === 'files') {
      onRevealPath?.(revealPath);
    }
  };

  function handleSelectTab(groupId: string, instanceId: string) {
    onChange(selectTab(stateRef.current, groupId, instanceId));
  }

  function handleOpenPanel(groupId: string, panelId: PanelId) {
    onChange(openPanelInGroup(stateRef.current, groupId, panelId));
  }

  function handleResizeSplit(splitId: string, ratio: number) {
    if (splitId.startsWith('split-responsive-')) {
      setResponsiveRatio(Math.max(0.2, Math.min(0.8, ratio)));
      return;
    }
    onChange(resizeSplit(stateRef.current, splitId, ratio));
  }

  function renderPanel(panel: PanelInstance): ReactNode {
    switch (panel.panelId) {
      case 'chat':
        return <ChatPortalSlot portalEl={chatPortalEl} />;
      case 'overview':
        return overview ?? <p className="nx-zone-empty">Overview unavailable.</p>;
      case 'files':
        return api ? <WorkspaceTool api={api} sid={sid} review={false} reveal={reveal} /> : <p className="nx-zone-empty">Workspace files unavailable.</p>;
      case 'review':
        return api ? <WorkspaceTool api={api} sid={sid} review={true} /> : <p className="nx-zone-empty">Review unavailable.</p>;
      case 'terminal':
        return api ? <Shell api={api} key={sid ?? 'default'} sid={sid} /> : <p className="nx-zone-empty">Terminal unavailable.</p>;
      case 'browser':
        return sid ? <ChatPortalSlot portalEl={browserPortal} />
          : <p className="nx-zone-empty">Select a chat to start supervised browsing.</p>;
      case 'logs':
        return logs;
      case 'routines':
        return routines;
      case 'worldview':
        return worldview ?? <p className="nx-zone-empty">Worldview extension unavailable.</p>;
      case 'avatar':
        return avatar ?? <p className="nx-zone-empty">Avatar stage unavailable.</p>;
      case 'office':
        return office ?? <p className="nx-zone-empty">Live Office unavailable.</p>;
      case 'work':
        return work ?? <p className="nx-zone-empty">Work &amp; Queue unavailable.</p>;
      case 'machine':
        return machine ?? <p className="nx-zone-empty">Machine &amp; Droid controls unavailable.</p>;
      default:
        return <p className="nx-zone-empty">Panel &ldquo;{panel.panelId}&rdquo; is unavailable.</p>;
    }
  }

  return (
    <View.Provider
      value={{
        splitOpen, setSplitOpen,
        rail: railVisible,
        wide,
        toggleRail,
        toggleOverview: handleToggleRight,
        toggleWorldview: handleToggleWorldview,
        openPanel: handleOpenSidePanel,
        worldviewOpen: state.mode === 'advanced' && containsPanel(state.root, 'worldview'),
        overviewOpen: sideOpen,
        chatToggle,
        sideOpen,
        terminalOpen: state.mode === 'advanced' && containsPanel(state.root, 'terminal'),
        sidebar: handleToggleRight,
        terminal: handleToggleTerminal,
        settings: onOpenSettings,
        layouts: onOpenLayouts,
        sessions: sessionsHost,
      }}
    >
      <div
        ref={rootRef}
        className="jg-wb"
        data-mode={state.mode}
        data-can-split={canSplit}
        data-template={state.templateId}
        data-rail={railVisible}
      >
        <div className="jg-wb-session-col nx-session-column" data-hidden={!railVisible || undefined}>
          <div ref={setSessionsHost} className="nx-chat nx-session-host" />
        </div>
        <div ref={canvasRef} className="jg-wb-canvas" data-drawer={drawer || undefined}
          onKeyDown={e => {
            if (drawer && e.key === 'Escape' && !e.defaultPrevented) {
              e.stopPropagation();
              handleToggleRight();
            }
          }}>
          <RecursiveNode
            node={effectiveTree}
            renderPanel={renderPanel}
            onSelectTab={handleSelectTab}
            onCloseTab={(gId, instId) => onChange(closeTab(stateRef.current, gId, instId))}
            onOpenPanel={handleOpenPanel}
            onSplitPanel={(gId, pId, dir) => onChange(splitGroupWithPanel(stateRef.current, gId, pId, dir))}
            onReorderTab={(gId, from, to) => onChange(reorderTabInGroup(stateRef.current, gId, from, to))}
            onMoveTab={(src, inst, dst, zone) => onChange(moveTabToGroup(stateRef.current, src, inst, dst, zone))}
            onResizeSplit={handleResizeSplit}
            onExtensionError={onExtensionError}
          />
          {drawer && <button type="button" className="jg-wb-dismiss" aria-label="Close right sidebar"
            onClick={handleToggleRight}>×</button>}
        </div>
        {createPortal(chat, chatPortalEl)}
        {sid && containsPanel(effectiveTree, 'browser') && createPortal(
          <SupervisedView key={sid} gateway={gateway} sessionId={sid}
            requestedUrl={browserUrl} requestSeq={browserRequestSeq} onHandled={onBrowserHandled} />,
          browserPortal,
        )}
      </div>
    </View.Provider>
  );
}

export { PanelActions };
