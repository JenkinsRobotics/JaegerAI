import test from 'node:test';
import assert from 'node:assert/strict';
import {
  BUILTIN_TEMPLATES,
  LEGACY_LAYOUT_STORAGE_KEY,
  WORKBENCH_STORAGE_KEY,
  applyTemplate,
  closeTab,
  computeDiagramRects,
  containsPanel,
  defaultWorkbenchState,
  deleteCustomTemplate,
  findGroupWithPanel,
  listGroups,
  loadWorkbenchState,
  migrateLegacyLayoutV1,
  moveTabToGroup,
  openPanelInGroup,
  openPanelInSideGroup,
  parseWorkbenchState,
  renameCustomTemplate,
  reorderTabInGroup,
  resetWorkbench,
  resizeSplit,
  resolveResponsiveTree,
  saveCustomTemplate,
  saveWorkbenchState,
  setMode,
  splitGroupWithPanel,
  toggleGroupCollapsed,
  toggleRightPanel,
  toggleTerminalPanel,
  type StorageLike,
} from './model.ts';

function memStorage(initial: Record<string, string> = {}): StorageLike & { data: Record<string, string> } {
  const data = { ...initial };
  return {
    data,
    getItem: (k) => data[k] ?? null,
    setItem: (k, v) => { data[k] = v; },
  };
}

test('built-in templates are recursive configurations and never evict chat', () => {
  const base = defaultWorkbenchState();
  assert.equal(base.mode, 'simple');
  assert.equal(BUILTIN_TEMPLATES.length, 5);
  for (const tpl of BUILTIN_TEMPLATES) {
    const applied = applyTemplate(base, tpl.id);
    assert.equal(applied.mode, 'advanced');
    assert.equal(applied.templateId, tpl.id);
    assert.ok(containsPanel(applied.root, 'chat'), `${tpl.name} must contain chat`);
    const rects = computeDiagramRects(applied.root);
    assert.ok(rects.length >= 2, `${tpl.name} produces valid diagram boxes`);
  }
  const def = applyTemplate(base, 'default');
  const rightGroup = findGroupWithPanel(def.root, 'overview');
  assert.ok(rightGroup, 'Default template puts overview in right panel group');
  assert.deepEqual(
    rightGroup.tabs.map((t) => t.panelId),
    ['overview', 'review', 'files'],
    'Default template groups Overview, Review, and Files as tabs in one right column (never squished)',
  );
});

test('opening, reordering, moving, splitting, resizing, and closing tabs works recursively', () => {
  let s = applyTemplate(defaultWorkbenchState(), 'basic');
  s = openPanelInSideGroup(s, 'overview');
  const right = findGroupWithPanel(s.root, 'overview')!;
  s = openPanelInGroup(s, right.id, 'files');
  s = openPanelInGroup(s, right.id, 'browser');
  assert.deepEqual(findGroupWithPanel(s.root, 'files')!.tabs.map((t) => t.panelId), ['overview', 'files', 'browser']);

  // Reorder tabs inside group
  s = reorderTabInGroup(s, right.id, 2, 0);
  assert.deepEqual(findGroupWithPanel(s.root, 'files')!.tabs.map((t) => t.panelId), ['browser', 'overview', 'files']);

  // Drag tab to create a vertical split on the right group
  const filesInst = findGroupWithPanel(s.root, 'files')!.tabs.find((t) => t.panelId === 'files')!;
  s = moveTabToGroup(s, right.id, filesInst.instanceId, right.id, 'bottom');
  assert.equal(listGroups(s.root).length, 3, 'dragging to bottom edge creates a nested split');

  // Resize split with clamping
  assert.equal(s.root.kind, 'split');
  s = resizeSplit(s, s.root.id, 0.99);
  assert.equal(s.root.kind === 'split' ? s.root.ratio : 0, 0.85, 'ratio clamps to max 0.85');
  s = resizeSplit(s, s.root.id, 0.01);
  assert.equal(s.root.kind === 'split' ? s.root.ratio : 0, 0.15, 'ratio clamps to min 0.15');

  // Collapse and expand secondary group (chat group cannot be collapsed)
  const filesGroup = findGroupWithPanel(s.root, 'files')!;
  s = toggleGroupCollapsed(s, filesGroup.id);
  assert.equal(findGroupWithPanel(s.root, 'files')!.collapsed, true);

  // Closing chat is blocked; closing last tab in secondary group prunes the empty group cleanly
  const chatGroup = findGroupWithPanel(s.root, 'chat')!;
  const chatInst = chatGroup.tabs.find((t) => t.panelId === 'chat')!;
  const afterChatClose = closeTab(s, chatGroup.id, chatInst.instanceId);
  assert.ok(containsPanel(afterChatClose.root, 'chat'), 'primary chat cannot be evicted');

  const afterFilesClose = closeTab(s, filesGroup.id, filesInst.instanceId);
  assert.equal(listGroups(afterFilesClose.root).length, 2, 'empty group collapses cleanly');
});

test('custom templates support save, replace, rename, delete, reset, and round-trip persistence', () => {
  const store = memStorage();
  let s = applyTemplate(defaultWorkbenchState(), 'quad');
  s = splitGroupWithPanel(s, findGroupWithPanel(s.root, 'review')!.id, 'worldview', 'horizontal');
  s = saveCustomTemplate(s, '  Mission Control ', 100);
  assert.equal(s.customTemplates.length, 1);
  assert.equal(s.customTemplates[0].name, 'Mission Control');

  // Replace by normalized name
  s = saveCustomTemplate(s, 'mission   control', 101);
  assert.equal(s.customTemplates.length, 1);

  // Rename
  s = renameCustomTemplate(s, s.customTemplates[0].id, 'Ops Deck');
  assert.equal(s.customTemplates[0].name, 'Ops Deck');

  saveWorkbenchState(s, store);
  const restored = loadWorkbenchState(store);
  assert.equal(restored.customTemplates[0].name, 'Ops Deck');
  assert.ok(containsPanel(restored.root, 'worldview'));

  // Delete active custom restores Default
  const deleted = deleteCustomTemplate(restored, restored.customTemplates[0].id);
  assert.equal(deleted.customTemplates.length, 0);
  assert.equal(deleted.templateId, 'default');

  const reset = resetWorkbench(s);
  assert.equal(reset.templateId, 'default');
  assert.equal(reset.customTemplates.length, 1, 'reset preserves custom templates');
});

test('responsive constraint resolver adapts narrow containers without overwriting saved desktop layout', () => {
  const desktop = applyTemplate(defaultWorkbenchState(), 'default');
  // Wide container renders full nested split tree
  const wideResolved = resolveResponsiveTree(desktop, 1440, 900);
  assert.equal(listGroups(wideResolved).length, 3);

  // Tablet / medium container consolidates secondary groups into 1 clean side column
  const mediumResolved = resolveResponsiveTree(desktop, 768, 900);
  assert.equal(listGroups(mediumResolved).length, 2);
  assert.equal(mediumResolved.kind, 'split');
  assert.equal(mediumResolved.kind === 'split' ? mediumResolved.direction : '', 'horizontal');

  // Phone projects an overlay without changing the saved split
  const phoneResolved = resolveResponsiveTree(desktop, 390, 844);
  assert.equal(phoneResolved.kind, 'split');
  assert.equal(phoneResolved.kind === 'split' ? phoneResolved.id : '', 'split-responsive-drawer');

  // Saved desktop state remains untouched!
  assert.equal(listGroups(desktop.root).length, 3);

  // Simple mode projects only chat while preserving Advanced tree
  const simple = setMode(desktop, 'simple');
  const simpleResolved = resolveResponsiveTree(simple, 1440, 900);
  assert.equal(listGroups(simpleResolved).length, 1);
  assert.equal(listGroups(simple.root).length, 3);
});

test('idempotent nexus.layout.v1 migration preserves custom templates, unavailable extensions, and v1 rollback key', () => {
  const v1Raw = JSON.stringify({
    mode: 'advanced',
    template: 'custom:ops',
    zones: { main: 'chat', right: 'future-plugin', bottom: 'terminal' },
    custom: [{ id: 'custom:ops', name: 'Ops', shape: 'default', zones: { main: 'chat', right: 'review', bottom2: 'files' } }],
  });
  const store = memStorage({ [LEGACY_LAYOUT_STORAGE_KEY]: v1Raw });
  const loaded = loadWorkbenchState(store);
  assert.equal(loaded.mode, 'advanced');
  assert.equal(loaded.templateId, 'custom:ops');
  assert.equal(loaded.customTemplates.length, 1);
  assert.ok(containsPanel(loaded.root, 'future-plugin'), 'unavailable extension is preserved in layout');
  const pluginTab = findGroupWithPanel(loaded.root, 'future-plugin')!.tabs.find((t) => t.panelId === 'future-plugin')!;
  assert.equal(pluginTab.unavailable, true);

  // Saving v2 never deletes v1 rollback representation
  saveWorkbenchState(loaded, store);
  assert.ok(store.data[WORKBENCH_STORAGE_KEY]);
  assert.equal(store.data[LEGACY_LAYOUT_STORAGE_KEY], v1Raw);

  // Malformed JSON recovers safely
  assert.equal(parseWorkbenchState('{broken'), null);
  assert.equal(migrateLegacyLayoutV1('[]'), null);
  assert.equal(loadWorkbenchState(memStorage({ [WORKBENCH_STORAGE_KEY]: '{broken' })).templateId, 'default');
});

test('toggleRightPanel and toggleTerminalPanel switch cleanly across Simple and Advanced modes', () => {
  let s = defaultWorkbenchState();
  assert.equal(s.mode, 'simple');
  s = toggleRightPanel(s);
  assert.equal(s.mode, 'advanced');
  s = toggleRightPanel(s);
  assert.equal(s.mode, 'simple');

  s = toggleTerminalPanel(s);
  assert.equal(s.mode, 'advanced');
  assert.ok(containsPanel(s.root, 'terminal'));
  s = toggleTerminalPanel(s);
  assert.ok(!containsPanel(s.root, 'terminal'));
});

test('regression: responsive synthetic group IDs route selectTab, openPanelInGroup, closeTab, and splitGroupWithPanel cleanly', () => {
  let desktop = applyTemplate(defaultWorkbenchState(), 'default');
  const resolved = resolveResponsiveTree(desktop, 768, 900);
  const secondary = listGroups(resolved).find((g) => g.id === 'group-responsive-secondary')!;
  assert.ok(secondary, 'narrow tablet resolves synthetic secondary group');

  // Selecting and closing tabs via the synthetic responsive group ID updates the underlying real groups
  const filesTab = secondary.tabs.find((t) => t.panelId === 'files')!;
  desktop = openPanelInGroup(desktop, secondary.id, 'browser');
  assert.ok(containsPanel(desktop.root, 'browser'), 'openPanelInGroup via synthetic ID adds Browser');

  desktop = closeTab(desktop, secondary.id, filesTab.instanceId);
  assert.ok(!containsPanel(desktop.root, 'files'), 'closeTab via synthetic ID removes Files');

  desktop = splitGroupWithPanel(desktop, secondary.id, 'logs', 'vertical');
  assert.ok(containsPanel(desktop.root, 'logs'), 'splitGroupWithPanel via synthetic ID adds Logs');
});

test('regression: migrateLegacyLayoutV1 handles empty zones, non-string zone corruption, duplicates, and unprefixed custom IDs', () => {
  const emptyZones = migrateLegacyLayoutV1(JSON.stringify({ mode: 'advanced', template: 'quad', zones: {} }))!;
  assert.ok(containsPanel(emptyZones.root, 'terminal'), 'empty zones fall back to template default');

  const unprefixed = migrateLegacyLayoutV1(JSON.stringify({
    mode: 'advanced',
    template: 'my1',
    zones: { main: 'chat', right: 'files', bottom: 'files', bottom2: 123 as unknown as string },
    custom: [{ id: 'my1', name: 'My One', zones: { main: 'chat', right: 'review' } }],
  }))!;
  assert.equal(unprefixed.templateId, 'custom:my1');
  const allPanelIds = listGroups(unprefixed.root).flatMap((g) => g.tabs.map((t) => t.panelId));
  assert.equal(allPanelIds.filter((id) => id === 'files').length, 1, 'duplicate zones are deduplicated');
});

test('folding projects a drawer and unfolding re-docks a saved stacked inspector without rewriting it', () => {
  const base = applyTemplate(defaultWorkbenchState(), 'basic');
  const stacked = splitGroupWithPanel(base, listGroups(base.root)[0].id, 'overview', 'vertical');
  const saved = JSON.stringify(stacked);
  for (const width of [390, 810, 390, 1440]) {
    const view = resolveResponsiveTree(stacked, width, 844);
    assert.ok(view.kind === 'split');
    assert.equal(view.direction, 'horizontal');
    assert.equal(view.id === 'split-responsive-drawer', width === 390);
    assert.ok(containsPanel(view.second, 'overview'));
    assert.equal(JSON.stringify(stacked), saved);
  }
  const terminal = toggleTerminalPanel(base);
  assert.equal(resolveResponsiveTree(terminal, 1440, 900), terminal.root);
});

test('folded panel selection follows the latest explicit action across groups and reload', () => {
  const initial = applyTemplate(defaultWorkbenchState(), 'default');
  const active = (state: typeof initial, width = 820) => {
    const side = listGroups(resolveResponsiveTree(state, width, 850))[1];
    return side.tabs.find(t => t.instanceId === side.activeTabId)?.panelId;
  };
  const term = openPanelInSideGroup(initial, 'terminal');
  assert.equal(active(term), 'terminal');
  const files = openPanelInSideGroup(term, 'files');
  assert.equal(active(files), 'files');
  const browser = openPanelInSideGroup(files, 'browser');
  assert.equal(active(browser), 'browser');
  const again = openPanelInSideGroup(browser, 'terminal');
  assert.equal(active(parseWorkbenchState(JSON.stringify(again))!, 390), 'terminal');
  const closed = closeTab(again, 'group-responsive-secondary', findGroupWithPanel(again.root, 'terminal')!.activeTabId);
  assert.equal(active(closed), 'browser');
});

test('split chat reserves both chat widths and uses a drawer when the dock cannot fit', () => {
  const desktop = openPanelInSideGroup(defaultWorkbenchState(), 'browser');
  const tight = resolveResponsiveTree(desktop, 855, 750, undefined, true);
  assert.equal(tight.id, 'split-responsive-drawer');
  for (const width of [1010, 1100, 1174, 1390]) {
    const view = resolveResponsiveTree(desktop, width, 820, 0.32, true);
    assert.equal(view.kind, 'split');
    if (view.kind === 'split') {
      assert.notEqual(view.id, 'split-responsive-drawer');
      assert.ok(view.ratio * width >= 681, 'both chats must fit');
      assert.ok((1 - view.ratio) * width >= 325, 'browser plus divider must fit');
    }
  }
});
