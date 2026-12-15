// Layout rules: templates, modes, moving panes, saved layouts and damaged stored data.
import test from 'node:test';
import assert from 'node:assert/strict';
import {
  DEFAULT_LAYOUT, PANE_NAMES, TEMPLATES, deleteCustom, diagramBoxes, findTemplate, loadLayout, movePane, parseLayout,
  removePane, saveAsTemplate, saveLayout, setMode, setTemplate, visibleZones, type Layout, type PaneId, type ZoneId,
} from './layout.ts';

function mem(): { s: Record<string, string>; getItem(k: string): string | null; setItem(k: string, v: string): void } {
  const s: Record<string, string> = {};
  return { s, getItem: (k) => s[k] ?? null, setItem: (k, v) => { s[k] = v; } };
}

test('a missing or damaged saved layout falls back to the default', () => {
  assert.deepEqual(parseLayout(null), DEFAULT_LAYOUT);
  assert.deepEqual(parseLayout('{not json'), DEFAULT_LAYOUT);
  assert.deepEqual(parseLayout('[]'), DEFAULT_LAYOUT);
  assert.deepEqual(parseLayout('{"mode":"x","zones":{"main":"logs","right":"chat","bottom":"nope"}}').zones, { main: 'chat' });
});

test('a pane sits in one zone only and chat is always the main pane', () => {
  const l = parseLayout(JSON.stringify({ zones: { main: 'chat', right: 'logs', bottom: 'logs' } }));
  assert.deepEqual(l.zones, { main: 'chat', right: 'logs' });
  const m = parseLayout(JSON.stringify({ zones: { right: 'browser' } }));
  assert.equal(m.zones.main, 'chat');
  assert.equal(m.zones.right, 'browser');
});

test('templates and modes change the arrangement; a mode change keeps it', () => {
  const base = DEFAULT_LAYOUT;
  const quad = setTemplate(setTemplate(base, 'quad'), 'terminal-deck');
  assert.deepEqual(quad.zones, { main: 'chat', bottom: 'terminal' }, 'the deck spans the bottom');
  const focus = setTemplate(base, 'focus');
  assert.deepEqual(focus.zones, { main: 'chat' });
  const simple = setMode(base, 'simple');
  assert.deepEqual(simple.zones, base.zones);
  assert.deepEqual(visibleZones(simple), { main: 'chat' });
  assert.deepEqual(visibleZones(quad), quad.zones);
  assert.equal(setTemplate(base, 'custom:nope' as Layout['template']), base);
});

test('dragging a pane onto a zone moves it and empties its old zone', () => {
  const l = movePane({...DEFAULT_LAYOUT,zones:{main:'chat',right:'logs'}}, 'browser', 'bottom');
  assert.deepEqual(l.zones, { main: 'chat', right: 'logs', bottom: 'browser' });
  const moved = movePane(l, 'logs', 'bottom');
  assert.deepEqual(moved.zones, { main: 'chat', bottom: 'logs' });
  assert.equal(movePane(l, 'logs', 'main'), l, 'nothing but chat can take the main zone');
  assert.equal(movePane(l, 'nope' as PaneId, 'right'), l);
  assert.equal(movePane(l, 'logs', 'nope' as ZoneId), l);
  assert.deepEqual(removePane(l, 'right').zones, { main: 'chat', bottom: 'browser' });
  assert.equal(removePane(l, 'main'), l);
});

test('saving an arrangement adds a named template, makes it active, and survives a reload', () => {
  const store = mem();
  const moved = movePane(DEFAULT_LAYOUT, 'browser', 'bottom');
  const saved = saveAsTemplate(moved, '  My deck ', 1000);
  assert.equal(saved.custom.length, 1);
  const t = saved.custom[0];
  assert.equal(t.name, 'My deck');
  assert.equal(t.builtin, false);
  assert.equal(t.zones.bottom, 'browser');
  assert.equal(saved.template, t.id);
  assert.equal(findTemplate(saved, t.id), t);
  saveLayout(saved, store);
  const back = loadLayout(store);
  assert.equal(back.template, t.id);
  assert.deepEqual(back.zones, saved.zones);
  assert.equal(back.custom[0].name, 'My deck');
  assert.equal(saveAsTemplate(moved, '   ').custom.length, 0, 'an empty name saves nothing');
  const gone = deleteCustom(back, t.id);
  assert.equal(gone.custom.length, 0);
  assert.equal(gone.template, 'default');
});

test('deleting an active Quad copy restores Default geometry without changing mode', () => {
  const saved = saveAsTemplate(setTemplate(DEFAULT_LAYOUT, 'quad'), 'Copy', 1);
  for (const mode of ['advanced', 'simple'] as const) {
    const gone = deleteCustom(setMode(saved, mode), saved.template);
    const expected = setMode(setTemplate(DEFAULT_LAYOUT, 'default'), mode);
    assert.deepEqual(gone, expected);
    const store = mem();
    saveLayout(gone, store);
    assert.deepEqual(loadLayout(store), expected);
  }
  const other = saveAsTemplate(saved, 'Other', 2);
  assert.deepEqual(deleteCustom(other, saved.template), { ...other, custom: [other.custom[1]] });
  const quad = setTemplate(other, 'quad');
  assert.deepEqual(deleteCustom(quad, 'quad'), quad);
});

test('saving the same normalized name updates its arrangement in place across reloads', () => {
  const first = saveAsTemplate(DEFAULT_LAYOUT, 'My Deck', 5);
  const updated = saveAsTemplate(setTemplate(first, 'quad'), '  my   DECK ', 6);
  assert.equal(updated.custom.length, 1);
  assert.equal(updated.template, first.template);
  const store = mem();
  saveLayout(updated, store);
  const restored = setTemplate(loadLayout(store), first.template);
  assert.equal(restored.shape, 'quad');
  assert.deepEqual(restored.zones, updated.zones);
});

test('all 21 distinct templates survive reload, even with a shared timestamp', () => {
  const store = mem();
  let layout = DEFAULT_LAYOUT;
  for (let i = 0; i < 21; i++) layout = saveAsTemplate(layout, `Layout ${i}`, 7);
  saveLayout(layout, store);
  const back = loadLayout(store);
  assert.equal(back.custom.length, 21);
  assert.equal(new Set(back.custom.map(t => t.id)).size, 21);
  assert.equal(back.custom[0].name, 'Layout 0');
  assert.equal(findTemplate(back, back.template)?.name, 'Layout 20');
});

test('saving a fresh layout keeps its Default shape when the active ID changes', () => {
  const saved = saveAsTemplate(setMode(DEFAULT_LAYOUT, 'advanced'), 'Fresh', 9);
  const back = parseLayout(JSON.stringify(saved));
  assert.equal(back.shape ?? back.template, 'default');
  assert.equal(back.shape, findTemplate(back, back.template)?.shape);
});

test('every template draws a diagram whose boxes match its zones', () => {
  for (const t of TEMPLATES) {
    const boxes = diagramBoxes(t.zones);
    const zones = [t.zones.main, t.zones.right, t.zones.bottom, t.zones.bottom2].filter(Boolean);
    assert.equal(boxes.length, zones.length, t.name);
    for (const [x, y, w, h] of boxes) {
      assert.ok(x >= 0 && y >= 0 && w > 0 && h > 0 && x + w <= 100 && y + h <= 64, `${t.name} box inside the frame`);
    }
  }
  assert.equal(PANE_NAMES.logs, 'Logs');
});

test('a full layout and custom templates round-trip through storage', () => {
  const store = mem();
  const l = setMode(setTemplate(saveAsTemplate(DEFAULT_LAYOUT, 'A', 5), 'quad'), 'simple');
  saveLayout(l, store);
  const back = loadLayout(store);
  assert.equal(back.mode, 'simple');
  assert.equal(back.template, 'quad');
  assert.equal(back.custom.length, 1);
  assert.equal(back.custom[0].id, 'custom:5');
  assert.equal(loadLayout(null).template, 'default');
});

test('fresh Simple view leaves the whole workspace for chat; selecting a preset opens Advanced', () => {
  assert.equal(loadLayout(null).mode, 'simple');
  assert.deepEqual(visibleZones(loadLayout(null)), { main: 'chat' });
  const layouts = TEMPLATES.map(t => visibleZones(setTemplate(loadLayout(null), t.id)));
  assert.deepEqual(layouts,[{main:'chat',right:'review',bottom:'terminal',bottom2:'files'},{main:'chat'},{main:'chat'},{main:'chat',bottom:'terminal'},{main:'chat',bottom:'terminal',bottom2:'review'}]);
  const quad = visibleZones(setTemplate(loadLayout(null), 'quad'));
  assert.ok(quad.bottom && quad.bottom2 && quad.bottom !== quad.bottom2);
});
test('dragging cannot evict the chat, and a saved split survives Simple mode', () => {
  const q = setTemplate(DEFAULT_LAYOUT, 'quad');
  assert.equal(movePane(q, 'chat', 'bottom'), q);
  const back = parseLayout(JSON.stringify(setMode(q,'simple')));
  assert.deepEqual(visibleZones(setMode(back,'advanced')),q.zones);
});
test('legacy presets migrate without replacing custom panes',()=>{
 const old={template:'default',mode:'advanced',zones:{main:'chat',right:'logs'},custom:[{id:'custom:u',name:'U',zones:{main:'chat',right:'logs'}}]};
 const restored=parseLayout(JSON.stringify(old));
 assert.equal(restored.zones.right,'review');assert.equal(restored.custom[0].zones.right,'logs');
});
