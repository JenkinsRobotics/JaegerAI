import {describe,it,expect} from 'vitest';
import {sections} from '../navigation';
import {SETTINGS_ITEMS,SETTINGS_ALIASES,settingsTarget} from './catalog';
import {TITLES} from '../operator-pages/catalog';
describe('settings navigation',()=>{
 it('gives each view one owning section',()=>{
  const rows=sections(()=>null).flatMap(s=>s.items.map(i=>({section:s.id,id:i.id})));
  expect(new Set(rows.map(r=>r.id)).size).toBe(rows.length);
  for (const item of SETTINGS_ITEMS) {
    expect(rows.find(row => row.id === item.id)?.section).toBe(item.group === 'Robot & Avatar' ? 'robot' : 'settings');
  }
 });
 it('keeps shared controls addressable in Settings without replacing their main views',()=>{
  for(const [alias,target] of Object.entries(SETTINGS_ALIASES)){
   expect(TITLES[alias]).toBeTruthy();expect(TITLES[target]).toBeTruthy();
   expect(settingsTarget(target)).toBe(alias);expect(settingsTarget(alias)).toBe(alias);
  }
 });
});
