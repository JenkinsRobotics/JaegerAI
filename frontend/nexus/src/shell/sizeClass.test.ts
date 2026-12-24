import { test } from 'node:test';
import assert from 'node:assert/strict';
import { isShortHeightViewport, resolveSizeClass } from './sizeClass.ts';

test('resolveSizeClass matches the 5 locked jaeger-design-tokens breakpoints', () => {
  assert.equal(resolveSizeClass(375), 'compact');
  assert.equal(resolveSizeClass(599), 'compact');
  assert.equal(resolveSizeClass(600), 'medium');
  assert.equal(resolveSizeClass(768), 'medium');
  assert.equal(resolveSizeClass(839), 'medium');
  assert.equal(resolveSizeClass(840), 'regular');
  assert.equal(resolveSizeClass(1024), 'regular');
  assert.equal(resolveSizeClass(1199), 'regular');
  assert.equal(resolveSizeClass(1200), 'expanded');
  assert.equal(resolveSizeClass(1440), 'expanded');
  assert.equal(resolveSizeClass(1599), 'expanded');
  assert.equal(resolveSizeClass(1600), 'wide');
  assert.equal(resolveSizeClass(2560), 'wide');
});

test('isShortHeightViewport detects phone landscape without affecting desktop', () => {
  assert.equal(isShortHeightViewport(844, 390), true);
  assert.equal(isShortHeightViewport(390, 844), false);
  assert.equal(isShortHeightViewport(1440, 480), false);
});
