import {test} from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
test('sidebar routes use native components, not full-app frames or placeholders',()=>{
 const source=readFileSync(new URL('../main.tsx',import.meta.url),'utf8');
 assert.equal(/COMING.has|<iframe[^>]+destination\./.test(source),false);
 for(const name of ['agents','connections','market','library','routines','inbox','account','notifications'])assert.ok(source.includes('./destinations/'+name),name);
});
