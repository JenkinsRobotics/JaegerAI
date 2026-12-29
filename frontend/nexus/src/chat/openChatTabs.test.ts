import test from 'node:test';
import assert from 'node:assert/strict';
import {createChatTabs} from './openChatTabs.ts';

test('refresh restores tab order; revisiting and blank selection do not overwrite it',()=>{
  let saved='';
  const storage={getItem:()=>saved,setItem:(_:string,value:string)=>{saved=value;}};
  const tabs=createChatTabs(storage);
  for(const id of ['a','b','c','b','']) tabs.open(id);
  const restored=createChatTabs(storage);
  assert.deepEqual(restored.snapshot(),['a','b','c']);
  restored.close('b');
  assert.deepEqual(createChatTabs(storage).snapshot(),['a','c']);
});
test('unavailable storage retains tabs between subscriptions',()=>{
  const tabs=createChatTabs({getItem:()=>'{',setItem:()=>{throw Error('blocked');}});
  let events=0;
  const off=tabs.subscribe(()=>events++);
  tabs.open('a');tabs.open('a');off();tabs.open('b');
  assert.equal(events,1);
  assert.deepEqual(tabs.snapshot(),['a','b']);
});
