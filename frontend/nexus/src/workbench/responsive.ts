import { PANEL_BY_ID, isValidPanelId } from '../registry/panels.ts';
import {
  containsPanel, findPrimaryGroup, listGroups, makeGroup, makeSplit,
  type PanelInstance, type WorkbenchGroupNode, type WorkbenchNode, type WorkbenchState,
} from './tree.ts';

export const SPLIT_CHAT_MIN = 2 * PANEL_BY_ID.chat.minWidthPx + 1;

export function canDockRoster(width: number, sideOpen: boolean, split: boolean): boolean {
  // Keep the roster collapsible as an overlay when two conversations need the space.
  if (split) return width >= SPLIT_CHAT_MIN + 316 + (sideOpen ? 365 : 0);
  return width >= (sideOpen ? 1020 : 840);
}

// --- Responsive Constraint Resolution (non-destructive render projection) ---

function minWidthForNode(node: WorkbenchNode, split = false): number {
  if (node.kind === 'group') {
    if (node.collapsed) return 44;
    let maxMin = split && containsPanel(node, 'chat') ? SPLIT_CHAT_MIN : 280;
    for (const t of node.tabs) {
      const def = isValidPanelId(t.panelId) ? PANEL_BY_ID[t.panelId] : undefined;
      if (def && def.minWidthPx > maxMin) maxMin = def.minWidthPx;
    }
    return maxMin;
  }
  if (node.direction === 'horizontal') {
    return minWidthForNode(node.first, split) + minWidthForNode(node.second, split);
  }
  return Math.max(minWidthForNode(node.first, split), minWidthForNode(node.second, split));
}

function minHeightForNode(node: WorkbenchNode): number {
  if (node.kind === 'group') {
    let maxMin = 160;
    for (const t of node.tabs) {
      const def = isValidPanelId(t.panelId) ? PANEL_BY_ID[t.panelId] : undefined;
      if (def && def.minHeightPx > maxMin) maxMin = def.minHeightPx;
    }
    return maxMin;
  }
  if (node.direction === 'vertical') {
    return minHeightForNode(node.first) + minHeightForNode(node.second);
  }
  return Math.max(minHeightForNode(node.first), minHeightForNode(node.second));
}

/**
 * Computes a container-aware render tree WITHOUT mutating the user's persisted WorkbenchState.
 * - Simple mode always projects ONLY the primary chat group.
 * - Narrow containers consolidate secondary groups into a single tabbed group beside or over Chat
 *   so no panel is ever forced below its readable minimum width.
 */
export function resolveResponsiveTree(
  state: WorkbenchState,
  containerWidth: number,
  containerHeight: number,
  responsiveRatio?: number,
  splitChat = false,
): WorkbenchNode {
  const primary = findPrimaryGroup(state.root) ?? makeGroup('group-main', ['chat']);
  if (state.mode === 'simple') {
    return {
      ...primary,
      tabs: primary.tabs.filter((t) => t.panelId === 'chat'),
      activeTabId: primary.tabs.find((t) => t.panelId === 'chat')?.instanceId ?? primary.activeTabId,
    };
  }
  if (containerWidth <= 0 || containerHeight <= 0) {
    return state.root;
  }
  const root = state.root;
  if (root.kind === 'group') return root;
  // A saved inspector below Chat is a sidebar, not an intentional terminal/log split.
  const stackedInspector = root.direction === 'vertical' && containsPanel(root.first, 'chat') &&
    listGroups(root.second).some(g => g.tabs.some(t => t.panelId !== 'terminal' && t.panelId !== 'logs'));
  const fits = root.direction === 'horizontal'
    ? root.ratio * containerWidth >= minWidthForNode(root.first, splitChat) &&
      (1 - root.ratio) * containerWidth >= minWidthForNode(root.second, splitChat) + 5
    : minWidthForNode(root, splitChat) <= containerWidth;
  const tooCramped = listGroups(root).length > 2 && containerWidth < 900;
  if (!stackedInspector && !tooCramped && fits && minHeightForNode(root) <= containerHeight) return root;

  // Otherwise consolidate all secondary tabs cleanly into one secondary group without losing tabs.
  const allGroups = listGroups(state.root);
  const secondaryTabs: PanelInstance[] = [];
  let activeSecondaryId = '';
  for (const g of allGroups) {
    for (const t of g.tabs) {
      if (t.panelId === 'chat') continue;
      if (!secondaryTabs.some((x) => x.panelId === t.panelId)) {
        secondaryTabs.push(t);
        if (!activeSecondaryId && g.activeTabId === t.instanceId) {
          activeSecondaryId = t.instanceId;
        }
      }
    }
  }
  if (secondaryTabs.length === 0) {
    return primary;
  }
  const resolvedActive =
    state.focusedTabId && allGroups.some(g => g.activeTabId === state.focusedTabId)
      && secondaryTabs.some(t => t.instanceId === state.focusedTabId)
      ? state.focusedTabId
      : activeSecondaryId || secondaryTabs[0].instanceId;

  const consolidatedSecondary: WorkbenchGroupNode = {
    kind: 'group',
    id: 'group-responsive-secondary',
    tabs: secondaryTabs,
    activeTabId: resolvedActive,
  };
  const chatOnly: WorkbenchGroupNode = {
    ...primary,
    tabs: primary.tabs.filter((t) => t.panelId === 'chat'),
    activeTabId: primary.tabs.find((t) => t.panelId === 'chat')?.instanceId ?? primary.activeTabId,
  };

  // Projection only: never write narrow-screen geometry to the saved tree.
  const minChat = minWidthForNode(chatOnly, splitChat);
  const minSide = minWidthForNode(consolidatedSecondary) + 5; // splitter
  if (containerWidth < minChat + minSide) {
    return makeSplit('split-responsive-drawer', 'horizontal', 0.5, chatOnly, consolidatedSecondary);
  }
  // The saved ratio is rounded to thousandths. Round the bounds inward too.
  const ratio = Math.max(Math.ceil(1000 * minChat / containerWidth) / 1000,
    Math.min(Math.floor(1000 * (1 - minSide / containerWidth)) / 1000, responsiveRatio ?? (state.templateId === 'default' ? 0.73 : 0.56)));
  return makeSplit('split-responsive-h', 'horizontal', ratio, chatOnly, consolidatedSecondary);
}
