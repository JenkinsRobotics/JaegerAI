import {test} from 'node:test';
import assert from 'node:assert/strict';
import {RestClient} from './rest.ts';
test('footer actions use the shared gateway and never succeed offline',async()=>{
 const requests:string[]=[];
 const {footer}=new RestClient({baseUrl:'http://localhost',fetchImpl:async (url,init)=>{
   requests.push(`${init?.method} ${new URL(String(url)).pathname}`);throw Error('offline');
 }});
 await assert.rejects(footer.approval('smart'),/offline/);
 await assert.rejects(footer.change('test','/workspace'),/offline/);
 await assert.rejects(footer.signIn(),/offline/);
 await assert.rejects(footer.markRead(['test']),/offline/);
 await assert.rejects(footer.apply('client','test'),/offline/);
 assert.deepEqual(requests,['PUT /v1/approvals/mode','PUT /v1/workspace/cwd','POST /v1/account/sign-in','POST /v1/notifications/read','POST /v1/updates/client/apply']);
});
