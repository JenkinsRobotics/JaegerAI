import {test} from 'node:test';
import assert from 'node:assert/strict';
import {RestClient} from './rest.ts';
test('tab actions use the shared API and reject offline sync',async()=>{
 const paths:string[]=[];
 const rest=new RestClient({baseUrl:'http://localhost',fetchImpl:async(url,init)=>{
   paths.push(`${init?.method} ${new URL(String(url)).pathname}`);throw Error('offline');
 }});
 await assert.rejects(rest.sidebarTabs.list(),/offline/);
 await assert.rejects(rest.sidebarTabs.set('office',true),/offline/);
 await assert.rejects(rest.pinChat('a/b',true),/offline/);
 assert.deepEqual(paths,['GET /v1/market/sidebar','PUT /v1/market/sidebar','PUT /v1/sessions/a%2Fb/pin']);
});
