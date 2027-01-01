import test from 'node:test';
import assert from 'node:assert/strict';
import { resolveHardwareObstruction } from './hardwareObstruction.ts';

test('Duo External Cover Portrait with right Dynamic Island / camera (466x678, safeRight=88) pushes icons below camera & Live Activity', () => {
  const spec = resolveHardwareObstruction({
    width: 466,
    height: 678,
    safeTop: 0,
    safeRight: 88,
    safeBottom: 20,
    safeLeft: 0,
    statusTrailing: 0,
    statusIslandBottom: 0,
  });
  assert.equal(spec.edge, 'right');
  assert.equal(spec.sideColumnWidthPx, 88);
  // Must clear both 162px idle clock/ring and 246px expanded Live Activity capsule while leaving >=210px for buttons
  assert.equal(spec.sideClearTopPx, 254);
});

test('Duo External Cover rotated 180deg (camera on left edge, safeLeft=88) flips obstruction edge to left', () => {
  const spec = resolveHardwareObstruction({
    width: 466,
    height: 678,
    safeTop: 0,
    safeRight: 0,
    safeBottom: 20,
    safeLeft: 88,
    statusTrailing: 0,
    statusIslandBottom: 0,
  });
  assert.equal(spec.edge, 'left');
  assert.equal(spec.sideColumnWidthPx, 88);
  assert.equal(spec.sideClearTopPx, 254);
});

test('Duo Internal Unfolded Landscape with right camera & clock (932x655, safeRight=86) clears top-right cluster and fits all 9 icons', () => {
  const spec = resolveHardwareObstruction({
    width: 932,
    height: 655,
    safeTop: 0,
    safeRight: 86,
    safeBottom: 16,
    safeLeft: 0,
    statusTrailing: 0,
    statusIslandBottom: 0,
  });
  assert.equal(spec.edge, 'right');
  assert.equal(spec.sideColumnWidthPx, 86);
  // 655 * 0.26 = 170px (> 112px clock/ring, and leaves 655 - 170 = 485px > 318px for all 9 Studio icons)
  assert.equal(spec.sideClearTopPx, 170);
  assert.ok(655 - spec.sideClearTopPx >= 318);
});

test('Duo Internal Unfolded rotated 90deg to Portrait (camera on top edge, safeTop=64) detects top obstruction', () => {
  const spec = resolveHardwareObstruction({
    width: 655,
    height: 932,
    safeTop: 64,
    safeRight: 0,
    safeBottom: 20,
    safeLeft: 0,
    statusTrailing: 0,
    statusIslandBottom: 0,
  });
  assert.equal(spec.edge, 'top');
  assert.equal(spec.sideClearTopPx, 74);
});

test('Standard iPhone 18 Pro Portrait (402x874, safeTop=59) detects top Dynamic Island', () => {
  const spec = resolveHardwareObstruction({
    width: 402,
    height: 874,
    safeTop: 59,
    safeRight: 0,
    safeBottom: 34,
    safeLeft: 0,
    statusTrailing: 0,
    statusIslandBottom: 0,
  });
  assert.equal(spec.edge, 'top');
  assert.equal(spec.sideClearTopPx, 69);
});

test('Mac Desktop (1440x900, zero insets) detects none and leaves classic left rail untouched', () => {
  const spec = resolveHardwareObstruction({
    width: 1440,
    height: 900,
    safeTop: 0,
    safeRight: 0,
    safeBottom: 0,
    safeLeft: 0,
    statusTrailing: 0,
    statusIslandBottom: 0,
  });
  assert.equal(spec.edge, 'none');
  assert.equal(spec.sideColumnWidthPx, 56);
  assert.equal(spec.sideClearTopPx, 12);
});

test('Inner iOS screen keeps tabs under the right widget even with only a top inset', () => {
  const portrait = { width: 655, height: 932, safeTop: 120, safeRight: 0, safeBottom: 20,
    safeLeft: 0, statusTrailing: 0, statusIslandBottom: 0, nativeIOS: true };
  const spec = resolveHardwareObstruction(portrait);
  assert.equal(spec.edge, 'right');
  assert.ok(spec.sideColumnWidthPx >= 80);
  assert.ok(spec.sideClearTopPx + portrait.safeTop >= 180);
  assert.equal(resolveHardwareObstruction({ ...portrait, width: 466 }).edge, 'top');
  assert.equal(resolveHardwareObstruction({ ...portrait, safeLeft: 86 }).edge, 'left');
  assert.equal(resolveHardwareObstruction({ ...portrait, nativeIOS: false }).edge, 'top');
});

test('native unfolded portrait preserves ordinary top and bottom camera edges', () => {
  const device = { width: 768, height: 840, safeTop: 54, safeRight: 0, safeBottom: 24,
    safeLeft: 0, statusTrailing: 0, statusIslandBottom: 0, nativeIOS: true };
  for (const safeTop of [54, 64]) {
    assert.equal(resolveHardwareObstruction({ ...device, safeTop }).edge, 'top');
  }
  assert.equal(resolveHardwareObstruction({ ...device, safeTop: 0, safeBottom: 56 }).edge, 'bottom');
  assert.equal(resolveHardwareObstruction({ ...device, statusIslandBottom: 140 }).edge, 'right');
});
