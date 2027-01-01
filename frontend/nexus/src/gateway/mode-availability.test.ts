import test from 'node:test';
import assert from 'node:assert/strict';
import { RestClient } from './rest.ts';
import { getAuthorizedSettings, updateAuthorizedSettings, getExecutionMode, resolveExecutionModeOptions } from './agentConfig.ts';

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

test('missing or contradictory authorization settings cannot appear enabled or saved', async () => {
  const incomplete = async () => Response.json({ok:true, settings:{direct_chat:true}});
  await assert.rejects(getAuthorizedSettings(incomplete), /both authorized/);
  const stale = async () => Response.json({ok:true,settings:{direct_chat:false,owner_autonomy:false}});
  await assert.rejects(updateAuthorizedSettings({owner_autonomy:true},stale), /did not confirm/);
});
