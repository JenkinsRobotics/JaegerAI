import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync,readdirSync} from 'node:fs';
import {validBackup} from '../gateway/settings.ts';
import {groups} from './catalog.ts';

test('the catalog has unique entries and no second list in Settings search',()=>{
 const ids=groups.flatMap(g=>g.rows.map(r=>r.id));
 assert.equal(new Set(ids).size,ids.length);
 const home=readFileSync(new URL('./SettingsHome.tsx',import.meta.url),'utf8');
 assert.doesNotMatch(home,/id:'mail-steward',label:/);
});

test('settings pages do not dispatch unsupported generic operations',()=>{
 const dir=new URL('./',import.meta.url);
 const bad:string[]=[];
 for(const file of readdirSync(dir).filter(f=>f.endsWith('.tsx'))){
   const source=readFileSync(new URL(file,dir),'utf8');
   for(const [,method,tab] of source.matchAll(/\.(read|save|action)\(\s*['"]([a-z-]+)['"]/g)){
     const supported=method==='action'?['plugins','providers','usage','backup']:
       method==='save'?['sessions','notifications','appearance']:['sessions','notifications','appearance','usage','plugins','providers'];
     if(!supported.includes(tab))bad.push(file+' '+method+' '+tab);
   }
 }
 assert.deepEqual(bad,[]);
});

test('backup editor and transport use the same complete preference schema',()=>{
 const page=readFileSync(new URL('./backup.tsx',import.meta.url),'utf8');
 assert.match(page,/import .*validBackup.*gateway\/settings/);
 const preferences={appearance:{font_size:14,theme:'dark',reduced_motion:false},
   sessions:{archive_days:3,idle_hide_hours:24,start_view:'new'},notifications:{desktop:false,sound:false}};
 assert.ok(validBackup({preferences}));
 assert.ok(!validBackup({preferences:{...preferences,extra:{}}}));
});
