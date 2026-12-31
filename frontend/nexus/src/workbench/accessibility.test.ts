import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import ts from 'typescript';
import { splitKeyRatio } from './split-keyboard.ts';

test('every workbench close-tab button is reachable by Tab', () => {
  const panelSrc = readFileSync(new URL('./PanelGroup.tsx', import.meta.url), 'utf8');
  assert.match(panelSrc, /closeLabel:\s*`Close \$\{label\} tab`/, 'PanelGroup must pass closeLabel to TabBar');
  const source = ts.createSourceFile('TabBar.tsx', readFileSync(new URL('../ui/TabBar.tsx', import.meta.url), 'utf8'), ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX);
  const closeButtons: ts.JsxOpeningElement[] = [];
  function visit(node: ts.Node): void {
    if (ts.isJsxOpeningElement(node) && node.tagName.getText(source) === 'button' &&
        node.attributes.properties.some(attr => ts.isJsxAttribute(attr) && attr.name.getText(source) === 'className' && attr.initializer?.getText(source).includes('jg-tab-close'))) {
      closeButtons.push(node);
    }
    ts.forEachChild(node, visit);
  }
  visit(source);
  assert.equal(closeButtons.length, 1, 'expected workbench close-tab control in TabBar');
  for (const button of closeButtons) {
    const tabIndex = button.attributes.properties.find(attr => ts.isJsxAttribute(attr) && attr.name.getText(source) === 'tabIndex');
    assert.ok(!tabIndex, 'close-tab button must remain in the normal Tab order');
  }
});

test('splitter Home and End reach its announced minimum and maximum', () => {
  assert.equal(splitKeyRatio('Home', 0.5, 'horizontal'), 0.15);
  assert.equal(splitKeyRatio('End', 0.5, 'horizontal'), 0.85);
  assert.equal(splitKeyRatio('Home', 0.5, 'vertical'), 0.15);
  assert.equal(splitKeyRatio('End', 0.5, 'vertical'), 0.85);
  assert.equal(splitKeyRatio('ArrowRight', 0.5, 'horizontal'), 0.54);
  assert.equal(splitKeyRatio('ArrowRight', 0.5, 'vertical'), null);
  assert.equal(splitKeyRatio('ArrowLeft', 0.5, 'horizontal', true), 0.4);
});
