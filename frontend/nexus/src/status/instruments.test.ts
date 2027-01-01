import test from 'node:test';
import assert from 'node:assert/strict';
import {initial,restore,keys,reorder,toggle,agentKey} from './instruments.ts';
test('layout recovery drops duplicates and missing instruments',()=>{
  assert.deepEqual(restore('{'),initial);
  const saved=restore(JSON.stringify({order:['alpha','alpha','unknown'],height:9999,hidden:['machine','bad']}));
  assert.equal(saved.order[0],'alpha'); assert.equal(saved.order.length,keys.length);
  assert.deepEqual(saved.hidden,['machine']); assert.equal(saved.height,720);
});
test('layout round trip preserves size, order, pins and visibility',()=>{
  const layout={...initial,wide:toggle([],'model'),pinned:toggle([],'ares'),hidden:toggle(initial.hidden,'modules'),order:reorder(keys,'machine','ares')};
  assert.deepEqual(restore(JSON.stringify(layout)),layout);
  assert.equal(layout.order[0],'machine');assert.deepEqual(layout.hidden,[]);
  assert.deepEqual(reorder(keys,'ares','unknown' as never),keys);
});
test('agent mapping does not attribute unknown work to either leader',()=>{
  assert.equal(agentKey('jaeger'),'ares');assert.equal(agentKey('@Alpha'),'alpha');assert.equal(agentKey('other'),'other');
});
test('legacy default shrinks once; custom height and independent density survive',()=>{
  assert.equal(restore('{"order":[],"height":302}').height,212);
  const saved=restore('{"order":[],"height":275,"wide":["alpha"],"compact":["alpha","ares","bad"]}');
  assert.deepEqual(saved.compact,['ares']);assert.equal(saved.height,275);
  assert.equal(restore(JSON.stringify({...saved,height:302})).height,302);
});

test('dragging across pin groups does not silently change the unpinned layout', () => {
  assert.deepEqual(reorder(keys,'alpha','ares',['alpha']),keys);
  assert.equal(reorder(keys,'alpha','ares',['alpha','ares'])[0],'alpha');
});
