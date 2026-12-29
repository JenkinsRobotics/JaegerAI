import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync,readdirSync} from 'node:fs';
test('Settings never embeds another Nexus document',()=>{
 const dir=new URL('./',import.meta.url);
 for(const f of readdirSync(dir).filter(f=>f.endsWith('.tsx'))){
   assert.equal(/<(iframe|object|embed)\b/i.test(readFileSync(new URL(f,dir),'utf8')),false,f);
 }
 const main=readFileSync(new URL('../main.tsx',dir),'utf8');
 assert.match(main,/if \(page === 'settings'\) \{\s*return <Suspense fallback=\{[^}]+\}>\s*<SettingsHome\b/);
 assert.match(main,/const SettingsHome = lazy\(\(\) => import\('\.\/settings\/SettingsHome\.tsx'\)/);
});
