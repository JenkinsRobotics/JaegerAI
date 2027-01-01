import {test} from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
test('sidebar routes use native components, not full-app frames or placeholders',()=>{
 const source=['main.tsx','work/WorkView.tsx'].map(file=>readFileSync(new URL('../'+file,import.meta.url),'utf8')).join('\n');
 assert.equal(/COMING.has|<iframe[^>]+destination\./.test(source),false);
 for(const name of ['agents','connections','market','library','routines','inbox','account','notifications'])assert.ok(source.includes('./destinations/'+name),name);
});
