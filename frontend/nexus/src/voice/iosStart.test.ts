import test from 'node:test';
import assert from 'node:assert/strict';
import { requestHomeVoice, takeHomeVoice } from './iosStart.ts';

test('a native voice launch survives mounting once and expires before a later visit', () => {
  assert.equal(takeHomeVoice(), undefined);
  requestHomeVoice('ios_lock_widget', 1);
  assert.equal(takeHomeVoice(2000), 'ios_lock_widget');
  assert.equal(takeHomeVoice(2001), undefined);
  requestHomeVoice(undefined, 3000);
  assert.equal(takeHomeVoice(16000), undefined);
});
