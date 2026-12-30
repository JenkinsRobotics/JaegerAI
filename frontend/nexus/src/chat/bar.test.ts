import {test} from 'node:test';
import assert from 'node:assert/strict';
import {safeLink,rankModels,withAttachments,wakeCommand} from './bar.ts';
test('links require web protocols without credentials',()=>{
  assert.equal(safeLink(' https://example.org/doc '),'https://example.org/doc');
  for(const s of ['javascript:x','file:///etc','https://a:***@example.org','bad'])assert.equal(safeLink(s),'');
});
test('attachment context remains distinct from the instruction',()=>{
 assert.match(withAttachments('review',[{name:'a.md',body:'Hello'}]),/^review\n[\s\S]*a.md[\s\S]*Hello/);
 assert.equal(withAttachments('plain',[]),'plain');
});
test('wake listening does not submit ordinary conversation',()=>{
 assert.equal(wakeCommand('I said hey Jaeger earlier'),'');assert.equal(wakeCommand('Hey, Jaeger! Explain this'),'Explain this');
});
test('provider, favorites, recent order and task preference',()=>{
 const models=[{id:'x',label:'Zulu',provider:'a'},{id:'y',label:'Alpha',provider:'b'}];
 assert.deepEqual(rankModels(models,'','',[],null,'curated',null).map(m=>m.id),['x','y']);
 assert.equal(rankModels(models,'','',['y'],null,'recent',null)[0].id,'y');
 assert.deepEqual(rankModels(models,'be','b',[],['x'],'alpha',null),[]);
 assert.equal(rankModels(models,'','',[],null,'coding',{coding_model:'y'})[0].id,'y');
});
import {toModelInfo} from '../gateway/rest.ts';
test('picker keeps provider display name, zero remaining, availability and explicit speed support',()=>{
 const m=toModelInfo({id:'a',provider:'local_mlx',provider_label:'On-Device MLX',provider_usage:{remaining_percent:0,five_hour_remaining_percent:95,weekly_remaining_percent:87},capabilities:{fast:true},available:false,chat_capable:false});
 assert.equal(m?.providerLabel,'On-Device MLX');assert.equal(m?.usage?.remaining_percent,0);
 assert.equal(m?.usage?.five_hour_remaining_percent,95);assert.equal(m?.usage?.weekly_remaining_percent,87);
 assert.equal(m?.capabilities?.fast,true);
 assert.equal(m?.available,false);assert.equal(m?.chatCapable,false);
 assert.equal(toModelInfo({id:'a',provider_usage:{remaining_percent:120}})?.usage,undefined);
});test('task scores outrank fallback; search includes the displayed provider',()=>{
 const a=[{id:'x',label:'A',providerLabel:'On-Device MLX',scores:{coding:1}},{id:'y',label:'B',providerLabel:'On-Device MLX',scores:{coding:4}}];
 assert.equal(rankModels(a,'On-Device','',[],null,'coding',{coding_model:'x'})[0]?.id,'y');
});
import * as bar from './bar.ts';
test('Shift+Enter favorites the first result by default; plain Enter alone picks',()=>{
 const actions:string[]=[];
 const press=(shift:boolean,visible:{id:string;label:string}[])=>bar.modelSearchKey('Enter',shift,visible,'',
   ()=>assert.fail(),id=>actions.push('star '+id),id=>actions.push('pick '+id));
 const first=[{id:'x',label:'Alpha'}];
 assert.equal(press(true,[]),false);
 press(true,first);
 press(false,first);
 assert.deepEqual(actions,['star x','pick x']);
});
test('model search: Down then Shift+Enter stars only the second visible row without picking',()=>{
 const actions:string[]=[];
 const models=[{id:'z',label:'Zulu'},{id:'a',label:'Alpha'}];
 let highlighted='';
 function press(key:string,shiftKey=false){
   return bar.modelSearchKey(key,shiftKey,models,highlighted,
     id=>{highlighted=id;},id=>actions.push('star '+id),id=>actions.push('pick '+id));
 }
 assert.equal(press('ArrowDown'),true);
 assert.equal(highlighted,'a');
 assert.equal(press('Enter',true),true);
 assert.deepEqual(actions,['star a']);
 press('Enter');
 press('ArrowUp');
 press('Enter');
 assert.deepEqual(actions,['star a','pick a','pick z']);
});

