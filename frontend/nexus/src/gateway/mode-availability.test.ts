import test from 'node:test';
import assert from 'node:assert/strict';
import { RestClient } from './rest.ts';
import { getExecutionMode, resolveExecutionModeOptions } from './agentConfig.ts';

test('access restrictions survive both Gateway clients and updates', async () => {
  const fetchImpl = async () => Response.json({
    ok: true, autonomy_mode: 'ask_on_write',
    modes: [{id:'ask_on_write',label:'Ask'}, {id:'full_access',label:'Full',disabled:true}],
  });
  const client = new RestClient({baseUrl:'http://localhost',fetchImpl});
  const state = await client.getExecutionMode();
  assert.deepEqual(state.modes, (await getExecutionMode(fetchImpl)).options);
  assert.equal(state.modes[1]?.disabled,true);
  assert.equal((await client.updateExecutionMode({autonomyMode:'ask_on_write'})).modes[1]?.disabled,true);
  assert.deepEqual(resolveExecutionModeOptions([]), []);
});
