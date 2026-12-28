import test from 'node:test';
import assert from 'node:assert/strict';
import { nativeThemeToNotify } from './nativeThemeGate.ts';

test('does not post the default dark theme before saved appearance loads', () => {
  assert.equal(nativeThemeToNotify({}), null);
  assert.equal(nativeThemeToNotify({ savedTheme: undefined, appearanceSettled: false }), null);
});

test('posts the saved theme, a query override, or dark only after appearance settles', () => {
  assert.equal(nativeThemeToNotify({ savedTheme: 'light' }), 'light');
  assert.equal(nativeThemeToNotify({ savedTheme: 'system' }), 'system');
  assert.equal(nativeThemeToNotify({ queryTheme: 'light' }), 'light');
  assert.equal(nativeThemeToNotify({ appearanceSettled: true }), 'dark');
  assert.equal(nativeThemeToNotify({ savedTheme: 'dark', appearanceSettled: true }), 'dark');
});
