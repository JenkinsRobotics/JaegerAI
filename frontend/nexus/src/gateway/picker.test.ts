import {test} from 'node:test';
import assert from 'node:assert/strict';
import {RestClient} from './rest.ts';
test('picker explicitly requests catalog refresh and never guesses a session override',async()=>{
 const paths:string[]=[];
 const rest=new RestClient({baseUrl:'http://localhost',fetchImpl:async url=>{paths.push(String(url));throw Error('offline');}});
 await assert.rejects(rest.listModels(true),/offline/);
 assert.equal(paths[0],'http://localhost/v1/models?refresh=1');
 await assert.rejects(rest.composer.selectModel('draft','local','test'),/offline/);
 assert.equal(paths[1],'http://localhost/v1/models/selection');
});

test('getRouting scopes by session_id and preserves session_selection contract',async()=>{
 const urls:string[]=[];
 const rest=new RestClient({baseUrl:'http://localhost',fetchImpl:async url=>{
   urls.push(String(url));
   return Response.json({
     ok:true,
     active:'grok:grok-4.7',
     routing:{primary:'codex:gpt-6.3-astra',global_primary:'codex:gpt-6.3-astra',session_model:'grok:grok-4.7',session_selection:true,fallback:'omlx:qwen'},
   });
 }});
 const r=await rest.getRouting('sess_alpha');
 assert.equal(urls[0],'http://localhost/v1/models/routing?session_id=sess_alpha');
 assert.equal(r.primary,'grok:grok-4.7');
 assert.equal(r.session_selection,true);
 assert.equal(r.session_model,'grok:grok-4.7');
 assert.equal(r.global_primary,'codex:gpt-6.3-astra');
});

import {catalog, modelTitle, selectable, toRoutingInfo} from './modelCatalog.ts';
import {effortLevels, effectiveEffort} from '../chat/composer-model.ts';

test('picker deduplicates exact routes, retains distinct connections and labels Gemini orchestration',()=>{
 const rows=catalog([
  {id:'codex:a',label:'A',provider:'codex',available:false},
  {id:'codex:a',label:'A',provider:'codex',available:true},
  {id:'openai:a',label:'A',provider:'openai'},
  {id:'agy-gemini:gemini-pro-orchestrator',label:'Orchestrator (Carbon)',provider:'agy-gemini'},
  {id:'b',chat_capable:false},{id:'c',available:false}
 ]);
 assert.deepEqual(rows.filter(selectable).map(modelTitle),['OpenAI · Codex · A','OpenAI · API · A','Google · Antigravity · Gemini Orchestrator (Carbon)']);
 assert.deepEqual(effortLevels(rows[2]),[]);
 assert.deepEqual(effortLevels({...rows[0],capabilities:{reasoning_efforts:['high','low','high','unknown']}}),['low','high']);
 assert.equal(effectiveEffort(['low','high'],'ultra'),'high');
});

test('chat overrides agent, which overrides the gateway',()=>{
 const routing={primary:'global',agent_model:'team'};
 assert.equal(toRoutingInfo({routing}).primary,'team');
 assert.equal(toRoutingInfo({routing:{...routing,session_model:'chat'}}).primary,'chat');
});

test('selection requires the same chat, route and effort on the response',async()=>{
 const calls:unknown[]=[];
 const rest=new RestClient({baseUrl:'http://localhost',fetchImpl:async(_u,i)=>{
  calls.push(JSON.parse(String(i?.body)));
  return Response.json({ok:true,session_id:'A',provider:'codex',routing:{primary:'X',session_model:'codex:A',session_effort:'high'}});
 }});
 await assert.rejects(rest.composer.selectModel(null,'codex','codex:A'));
 await assert.rejects(rest.composer.followDefault(''));
 assert.equal(calls.length,0);
 await assert.rejects(rest.composer.selectModel('B','codex','codex:A'));
 await assert.rejects(rest.composer.selectModel('A','codex','codex:A','low'));
 assert.equal((await rest.composer.selectModel('A','codex','codex:A','high')).primary,'codex:A');
 assert.deepEqual(calls.at(-1),{scope:'chat',session_id:'A',provider:'codex',model:'codex:A',effort:'high'});
});

test('live check requires a verified response from the exact candidate',async()=>{
 const rest=new RestClient({baseUrl:'http://localhost',fetchImpl:async()=>Response.json({
  ok:true,mode:'live',routes:[{model_id:'a',verified:true}],reply:'OK'
 })});
 assert.equal(await rest.checkChatModel('a'),true);
 assert.equal(await rest.checkChatModel('b'),false);
});
