import test from 'node:test';
import assert from 'node:assert/strict';
import {summarize} from './summary.ts';
const goal={goal_id:'g',title:'Restore',domain:'engineering',priority:1,status:'active'};
const task={goal_id:'g',item_id:'t',title:'Backup',brief:'',state:'done' as const};
test('unknown queue never appears empty; completed tasks do not close goals',()=>{
  assert.equal(summarize([goal]).gaps,undefined);
  assert.deepEqual(summarize([goal],[]).gaps,[goal]);
  assert.deepEqual(summarize([goal],[task]).gaps,[goal]);
  assert.deepEqual(summarize([goal],[{...task,state:'working'}]).gaps,[]);
  assert.deepEqual(summarize([goal],[{...task,goal_id:'other',state:'ready'}]).gaps,[goal]);
});
