import { test } from 'node:test';
import assert from 'node:assert/strict';
import {
  DEFAULT_EFFORT,
  EFFORTS,
  EFFORT_FAILED_TITLE,
  effortFromValue,
  effortLabel,
  effortNeedsSave,
  effortTitle,
  visibleEffort,
  type EffortSave,
} from './composer-model.ts';

test('effort label mapping: full thinking ladder in menu order', () => {
  assert.deepEqual(EFFORTS.map(effortLabel), ['Off', 'Min', 'Low', 'Med', 'High', 'XHigh', 'Max', 'Ultra']);
  assert.equal(effortLabel('none'), 'Off');
  assert.equal(effortLabel('minimal'), 'Min');
  assert.equal(effortLabel('low'), 'Low');
  assert.equal(effortLabel('medium'), 'Med');
  assert.equal(effortLabel('high'), 'High');
  assert.equal(effortLabel('xhigh'), 'XHigh');
  assert.equal(effortLabel('max'), 'Max');
  assert.equal(effortLabel('ultra'), 'Ultra');
});

test('the gateway value is read from reasoning_effort, case and spacing ignored; anything else is the default', () => {
  assert.equal(effortFromValue('off'), 'none');
  assert.equal(effortFromValue('none'), 'none');
  assert.equal(effortFromValue('min'), 'minimal');
  assert.equal(effortFromValue('low'), 'low');
  assert.equal(effortFromValue(' Med '), 'medium');
  assert.equal(effortFromValue('HIGH'), 'high');
  assert.equal(effortFromValue('xhigh'), 'xhigh');
  assert.equal(effortFromValue('MAX'), 'max');
  assert.equal(effortFromValue('ultra'), 'ultra');
  assert.equal(effortFromValue('medium'), 'medium');
  assert.equal(effortFromValue('extreme'), DEFAULT_EFFORT);
  assert.equal(effortFromValue(undefined), DEFAULT_EFFORT);
  assert.equal(effortFromValue(null), DEFAULT_EFFORT);
  assert.equal(effortFromValue(2), DEFAULT_EFFORT);
  assert.equal(DEFAULT_EFFORT, 'medium');
});

test('next value: the old value stays while saving and after a failure; the choice shows once saved', () => {
  const saving: EffortSave = { chosen: 'high', state: 'saving' };
  const saved: EffortSave = { chosen: 'high', state: 'saved' };
  const failed: EffortSave = { chosen: 'high', state: 'failed' };
  assert.equal(visibleEffort('low', null), 'low');
  assert.equal(visibleEffort('low', saving), 'low', 'saving keeps the old value');
  assert.equal(visibleEffort('low', saved), 'high', 'a taken choice is shown');
  assert.equal(visibleEffort('low', failed), 'low', 'a failed choice keeps the old value');
});

test('a failed save is the one case that sets the failure title', () => {
  assert.equal(effortTitle(null), 'Reasoning effort');
  assert.equal(effortTitle({ chosen: 'low', state: 'saving' }), 'Reasoning effort');
  assert.equal(effortTitle({ chosen: 'low', state: 'saved' }), 'Reasoning effort');
  assert.equal(effortTitle({ chosen: 'low', state: 'failed' }), EFFORT_FAILED_TITLE);
  assert.equal(EFFORT_FAILED_TITLE, 'Could not change effort');
});

test('a save starts only for a different value, never while one is already running', () => {
  assert.equal(effortNeedsSave('medium', null, 'high'), true);
  assert.equal(effortNeedsSave('medium', null, 'medium'), false, 'the value in force needs no save');
  assert.equal(effortNeedsSave('low', { chosen: 'high', state: 'saving' }, 'low'), false, 'a save is running');
  assert.equal(effortNeedsSave('low', { chosen: 'high', state: 'failed' }, 'high'), true, 'retry after a failure');
  assert.equal(effortNeedsSave('high', { chosen: 'high', state: 'saved' }, 'medium'), true, 'the state caught up with the save');
});
