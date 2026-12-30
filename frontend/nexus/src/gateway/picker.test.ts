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
