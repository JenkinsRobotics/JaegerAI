import test from 'node:test';
import assert from 'node:assert/strict';
import { pluginOwnerPage } from './plugin-pages.ts';

test('only active registered workflows can link to their own local owner page', () => {
  assert.equal(pluginOwnerPage('avatar-production', 'record', true), '/v1/plugins/avatar-production/record');
  assert.equal(pluginOwnerPage('youtube-publisher', 'studio', true), '/v1/plugins/youtube-publisher/studio');
  assert.equal(pluginOwnerPage('avatar-production', 'studio', true), undefined);
  assert.equal(pluginOwnerPage('other', 'record', true), undefined);
  assert.equal(pluginOwnerPage('youtube-publisher', 'studio', false), undefined);
});
