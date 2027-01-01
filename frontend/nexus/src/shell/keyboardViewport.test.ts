import assert from 'node:assert/strict';
import test from 'node:test';
import { typingRect } from './keyboardViewport.ts';

test('native overlap, visual resize, and layout resize consume the same keyboard once', () => {
  const visible = {top:0, height:453};
  for (const layout of [780, 650, 453]) {
    assert.deepEqual(typingRect(layout,780,layout,0,327,true),visible);
    assert.deepEqual(typingRect(layout,780,453,0,327,true),visible);
  }
  assert.deepEqual(typingRect(453,780,453,0,0,true),visible);
  assert.deepEqual(typingRect(780,780,453,0,0,true),visible);
});

test('follow visual pan, ignore browser chrome and restore full height on dismissal', () => {
  assert.deepEqual(typingRect(780,780,396,160,327,true),{top:160, height:396});
  assert.equal(typingRect(780,780,752,0,0,true),null);
  assert.equal(typingRect(780,780,780,0,0,false),null);
  assert.equal(typingRect(453,780,453,0,0,false),null);
});
