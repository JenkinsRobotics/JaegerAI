import test from 'node:test';
import assert from 'node:assert/strict';
import {groups} from './catalog.ts';
test('settings destinations follow the 1.0.3 donor order including optional plugins',()=>{
 assert.deepEqual(groups.map(g=>g.rows.map(r=>r.id)),[['billing','usage','sessions','backup'],['models','providers','control-plane'],['appearance','notifications','keybinds'],['gateway','system'],['about','documentation','plugins','advanced']]);
 for(const row of groups.flatMap(g=>g.rows))assert.ok(row.label && row.icon && row.description);
});
