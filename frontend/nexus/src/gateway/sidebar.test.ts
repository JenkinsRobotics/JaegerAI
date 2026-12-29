import {test} from 'node:test';
import assert from 'node:assert/strict';
import {RestClient} from './rest.ts';
test('sidebar requests are scoped to Jaeger and reject unconfirmed actions',async()=>{
 const requests:string[]=[];
 const rest=new RestClient({baseUrl:'http://localhost',fetchImpl:async(url,init)=>{
   requests.push(`${init?.method} ${String(url).replace('http://localhost','')} ${init?.body||''}`.trim());throw Error('offline');
 }});
 await assert.rejects(rest.navigation.status());
 await assert.rejects(rest.navigation.agents());
 await assert.rejects(rest.navigation.createAgent('Test'));
 await assert.rejects(rest.navigation.createGroup('Test',['a','b']));
 await assert.rejects(rest.navigation.chat('a'));
 await assert.rejects(rest.workspace.list('/project',true));
 assert.deepEqual(requests,['GET /v1/navigation/status','GET /v1/agents','POST /v1/agent-profiles {"name":"Test"}',
 'POST /v1/sessions/groups {"title":"Test","agent_ids":["a","b"]}','POST /v1/sessions/with-agent {"agent_id":"a"}',
 'GET /v1/workspace/fs/list?path=%2Fproject&show_ignored=true']);
});

test('New agent only creates profiles and never retries against Office',async()=>{
 const requests:string[]=[];
 const redirects: Array<RequestRedirect | undefined>=[];
 const confirmed={ok:true,agent:{agent_id:'profile-1',name:'Test'}};
 let reply=Response.json({ok:true,role:{role_id:'office',name:'Test'}});
 const rest=new RestClient({baseUrl:'http://localhost',fetchImpl:async(url,init)=>{
   requests.push(`${init?.method} ${url} ${init?.body}`);
   redirects.push(init?.redirect);
   return reply;
 }});
 const create=()=>rest.navigation.createAgent('Test');
 await assert.rejects(create());
 for(const status of [404,405,501]){
   reply=Response.json({}, {status});
   await assert.rejects(create());
 }
 for(const body of [{agent:confirmed.agent},{...confirmed,supported:false},{...confirmed,unsupported:true},
   {...confirmed,error:'unsupported'},{...confirmed,role:{}},{ok:true,agent:{agent_id:' ',name:'Test'}},
   {ok:true,agent:{agent_id:'profile-1',name:'Other'}}]){
   reply=Response.json(body);
   await assert.rejects(create());
 }
 reply=Response.json(confirmed,{status:201});
 assert.deepEqual(await create(),{id:'profile-1',name:'Test'});
 assert.ok(redirects.every(mode=>mode==='error'));
 assert.deepEqual(requests,Array(12).fill('POST http://localhost/v1/agent-profiles {"name":"Test"}'));
});

test('navigation.openPersistent requests F-018 canonical sess_bot_<id> and preserves legacy_session_id',async()=>{
 const requests:string[]=[];
 const rest=new RestClient({baseUrl:'http://localhost',fetchImpl:async(url,init)=>{
   requests.push(`${init?.method} ${String(url).replace('http://localhost','')} ${init?.body||''}`.trim());
   return Response.json({
     ok:true,
     session:{
       session_id:'sess_bot_systems_principal',
       canonical_session_id:'sess_bot_systems_principal',
       legacy_session_id:'sess_phone_home_systems_principal',
       title:'Systems Principal',
       updated_at:10,
       agent_id:'systems_principal',
       is_home:true,
     },
   });
 }});
 const session=await rest.navigation.openPersistent!('systems_principal');
 assert.equal(session.sessionId,'sess_bot_systems_principal');
 assert.equal(session.canonicalSessionId,'sess_bot_systems_principal');
 assert.equal(session.legacySessionId,'sess_phone_home_systems_principal');
 assert.equal(session.isHome,true);
 assert.equal(session.agentId,'systems_principal');
 assert.deepEqual(requests,['POST /v1/sessions/with-agent {"agent_id":"systems_principal","persistent":true,"canonical":true}']);
});

test('explicit Alpha open accepts only her canonical internal DM; ordinary lists still hide it', async () => {
 const {toSessionSummary}=await import('./rest.ts');
 const metadata={internal:true,kind:'bot_dm',bot_id:'alpha'};
 const row={agent_id:'alpha',is_home:true,session_id:'sess_bot_alpha',canonical_session_id:'sess_bot_alpha',metadata};
 const open=(session:unknown)=>new RestClient({baseUrl:'http://localhost',fetchImpl:async()=>Response.json({ok:true,session})}).navigation.openPersistent!('alpha');
 assert.equal(toSessionSummary(row),null);
 assert.equal((await open(row)).sessionId,row.session_id);
 assert.equal(toSessionSummary(row),null);
 for(const change of [{metadata:{...metadata,hidden:true}},{metadata:{...metadata,kind:'worker'}},{metadata:{...metadata,bot_id:'other'}},{agent_id:'other'},{canonical_session_id:'other'},{is_home:false}]) {
   await assert.rejects(open({...row,...change}),/Persistent session not confirmed/);
 }
});
test('named task is a direct session, not a group or persistent home',async()=>{
 const rest=new RestClient({baseUrl:'http://localhost',fetchImpl:async(url,init)=>{
   assert.equal(new URL(String(url)).pathname,'/v1/sessions/with-agent');
   assert.deepEqual(JSON.parse(String(init?.body)),{agent_id:'alpha',title:'Review'});
   return Response.json({session:{session_id:'sess_review',agent_id:'alpha',title:'Review'}});
 }});
 assert.equal((await rest.navigation.chat('alpha',' Review ')).sessionId,'sess_review');
});
