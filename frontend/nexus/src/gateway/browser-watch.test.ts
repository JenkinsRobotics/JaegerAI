import test from 'node:test';
import assert from 'node:assert/strict';
import { toBrowserActionResult, toBrowserGrantRecord } from './rest.ts';

test('browser controls preserve page identity and discard values from snapshot controls', () => {
  const grant = toBrowserGrantRecord({page_id:'tab1', url:'https://example.org', paused:true, selected:false, opened:false});
  assert.equal(grant?.paused, true);
  assert.equal(grant?.selected, false);
  assert.equal(grant?.opened, false);
  const result = toBrowserActionResult({page_id:'tab1', viewport:{width:390,height:844},
    elements:[{index:8, value:'secret', tag:'input', text:'Search'}, {index:'invalid'}]});
  assert.equal(result.page_id, 'tab1');
  assert.equal(result.viewport?.height, 844);
  assert.deepEqual(result.elements, [{index:8, tag:'input', text:'Search'}]);
  assert.equal(toBrowserActionResult(null).ok, false);
});
