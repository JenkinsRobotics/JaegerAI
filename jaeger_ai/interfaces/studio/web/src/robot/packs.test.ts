import { expect, test } from 'vitest';
import { arrange, kindOf, shelve, type Pack } from './packs.ts';
import type { Look } from './players.ts';

const look = (pack: string, key: string, adapter: string): Look => ({ pack, key, name: key, format: '', adapter, playable: true, body: true, reason: '' });
const pack = (name: string, version: string): Pack => ({ pack: name, name, version, description: '', author: '', license: '', card: true });

test('packs are joined with their looks, filtered and sorted', () => {
  const shelf = shelve([pack('b', '0.10.0'), pack('a', '0.2.0')],
    [look('a', 'rig', 'nori-3d'), look('b', 'face', 'nori-led'), look('b', 'pic', 'image'), look('broken', '', '')]);
  expect(shelf.map(p => p.pack)).toEqual(['a', 'b', 'broken']);
  expect(kindOf(shelf[0].looks[0])).toBe('3d');
  expect(arrange(shelf, '', 'led', { by: 'name', down: false }).map(p => p.pack)).toEqual(['b']);
  expect(arrange(shelf, '', 'all', { by: 'version', down: true }).map(p => p.pack)).toEqual(['b', 'a', 'broken']);
  expect(arrange(shelf, 'BRO', 'all', { by: 'name', down: false }).map(p => p.pack)).toEqual(['broken']);
});

test('one rig adapter can expose 2D, 3D and LED representations',()=>{
 expect(kindOf(look('jaeger','mascot_2d','jaeger-head'))).toBe('2d');
 expect(kindOf(look('jaeger','mascot_3d','jaeger-head'))).toBe('3d');
 expect(kindOf(look('jaeger','mascot_led','jaeger-head'))).toBe('led');
 expect(kindOf(look('pill_bot','screen','pillbot'))).toBe('led');
 expect(kindOf(look('pill_bot','obsidian','pillbot'))).toBe('2d');
});


test('persona-only packs remain discoverable without renderable looks', () => {
  const shelf = shelve([pack('persona', '1.0.0')], []);
  expect(shelf.map(p => p.pack)).toEqual(['persona']);
  expect(shelf[0].looks).toEqual([]);
});
