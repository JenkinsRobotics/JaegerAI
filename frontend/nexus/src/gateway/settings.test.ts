import {test} from 'node:test';
import assert from 'node:assert/strict';
import {RestClient} from './rest.ts';

test('settings passes scoped requests and rejects unconfirmed responses', async () => {
  const requests: unknown[] = [];
  const result = {theme:'light', font_size:14, reduced_motion:false};
  const client = new RestClient({baseUrl:'http://localhost', fetchImpl:async (url, init) => {
    requests.push([url, init?.method, JSON.parse(String(init?.body))]);
    return Response.json(requests.length === 1 ? {ok:true, result} : {});
  }});
  assert.deepEqual(await client.settings.save('appearance', {theme:'light'}), result);
  await assert.rejects(client.settings.read('sessions'));
  await assert.rejects(client.settings.action('backup','export'));
  assert.deepEqual(requests, [
    ['http://localhost/v1/settings/save','POST',{tab:'appearance',patch:{theme:'light'}}],
    ['http://localhost/v1/settings/read','POST',{tab:'sessions'}],
    ['http://localhost/v1/settings/action','POST',{tab:'backup',action:'export',input:{}}],
  ]);
});

test('invalid settings and foreign backup data never leave the client', async () => {
  let count = 0;
  const client = new RestClient({baseUrl:'http://localhost', fetchImpl:async () => {
    count++;
    return Response.json({ok:true,result:{other:true}});
  }});
  await assert.rejects(client.settings.action('backup','import',{preferences:{foreign:'unexpected'}}));
  await assert.rejects(client.settings.save('sessions',{start_view:'unexpected'}));
  await assert.rejects(client.settings.action('other','unsupported',{data:'unexpected'}), /Unsupported/);
  assert.equal(count,0);
  await assert.rejects(client.settings.read('sessions'));
  assert.equal(count,1);
});
