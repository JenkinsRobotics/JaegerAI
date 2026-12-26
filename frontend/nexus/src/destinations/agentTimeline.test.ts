import {test} from 'node:test';
import assert from 'node:assert/strict';
import {timeline} from './agentTimeline.ts';
import {toBotExchangeRecord} from '../gateway/rest.ts';

test('preserves replies, chronological order and participant boundaries',()=>{
  const ex = toBotExchangeRecord({exchange_id:'1',source_bot_id:'ares',target_bot_id:'vale',request_text:'check',reply_text:'done',created_at:1700000000,updated_at:1700000002,status:'completed'})!;
  const dm = [{id:1,role:'user',content:'hello',created_at:1700000001000,metadata:{}}];
  const run = (filter:'All'|'Direct'|'Ares'|'Team') => timeline('vale','Vale',dm,[ex,{...ex,target_bot_id:'other'}],filter).map(r=>r.body);
  assert.deepEqual(run('All'),['check','hello','done']);
  assert.deepEqual(run('Direct'),['hello']);
  assert.deepEqual(run('Ares'),['check','done']);
  assert.deepEqual(run('Team'),[]);
});
