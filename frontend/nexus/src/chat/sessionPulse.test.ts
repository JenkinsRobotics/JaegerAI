import {test} from 'node:test';
import assert from 'node:assert/strict';
import {sessionPulse} from './sessionPulse.ts';
const sessions=[{sessionId:'main'},{sessionId:'task'}];
test('attention wins per session, not across concurrent work',()=>{
 const sets={runningIds:new Set(['main','task']),needsInputIds:new Set(['main'])};
 assert.deepEqual(sessionPulse([...sessions,sessions[1]],sets,true),{tone:'attention',label:'1 Needs attention · 1 Running'});
 sets.needsInputIds.clear();assert.equal(sessionPulse(sessions,sets,true).label,'2 Running');
 sets.runningIds.clear();assert.equal(sessionPulse(sessions,sets,true).tone,'idle');
});
test('lost connection overrides stale agent flags',()=>{
 assert.equal(sessionPulse(sessions,{},false,true).tone,'offline');
});
