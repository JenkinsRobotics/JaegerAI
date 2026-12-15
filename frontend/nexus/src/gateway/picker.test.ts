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
