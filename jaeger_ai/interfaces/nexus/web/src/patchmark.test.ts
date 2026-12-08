import { test } from 'node:test';
import assert from 'node:assert/strict';
import { healStreamingInline as healUiKit } from '../../../../../packages/jaeger-ui-kit/src/patchmark/heal.ts';
import { healStreamingInline as healStudio } from '../../../studio/web/src/vendor/patchmark/heal.ts';

for (const [label, heal] of [
  ['ui-kit', healUiKit],
  ['studio', healStudio],
] as const) {
  test(`${label} patchmark heal: single tilde (~1hr, ~/.jaeger/) never closes as strikethrough while streaming`, () => {
    const sample =
      'Monarch dropped — the access token likely expired (it had ~1hr expiry).\nLet me refresh it and reconnect.';
    assert.equal(heal(sample), sample);
    const homePath = 'Reading config from ~/.jaeger/mcp_servers.json now...';
    assert.equal(heal(homePath), homePath);
  });

  test(`${label} patchmark heal: explicit double-tilde ~~strikethrough still heals while streaming`, () => {
    assert.equal(heal('Old ~~deprecated value'), 'Old ~~deprecated value~~');
    assert.equal(heal('Done ~~old~~ and ~1hr new'), 'Done ~~old~~ and ~1hr new');
  });
}
