import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import {
  AVATAR_CAMERA_REQUIRED,
  getBundledCharacters,
  hasBundledVrm,
  mergeLocalPortraitCharacters,
  resolveDefaultCharacter,
  resolveEffectiveRenderMode,
  selectCharacterById,
} from './avatarSlateModel.ts';
import {
  listLocalPortraitCharacters,
  listRemoteAvatars,
  setAvatarLoopCharacter,
  startAvatarLoop,
  stopAvatarLoop,
} from '../gateway/avatarHomeClient.ts';

const slateSource = readFileSync(fileURLToPath(new URL('./AvatarSlate.tsx', import.meta.url)), 'utf8');
const pickerSource = readFileSync(fileURLToPath(new URL('./CharacterPicker.tsx', import.meta.url)), 'utf8');
const cssSource = readFileSync(fileURLToPath(new URL('./avatar-home.css', import.meta.url)), 'utf8');
const homeSource = readFileSync(fileURLToPath(new URL('../overview/Home.tsx', import.meta.url)), 'utf8');

test('Avatar Home defaults to Ares, supports character selection, and gracefully falls back when no VRM is bundled', () => {
  const characters = getBundledCharacters();
  const def = resolveDefaultCharacter(characters);
  assert.equal(def.id, 'ares');
  assert.equal(def.name, 'Ares');
  assert.equal(resolveEffectiveRenderMode(def), 'procedural');
  assert.equal(hasBundledVrm(def), false);

  const jaeger = selectCharacterById(characters, 'jaeger');
  assert.equal(jaeger.id, 'jaeger');
  assert.equal(jaeger.name, 'Jaeger');

  const fallback = selectCharacterById(characters, 'nonexistent-character');
  assert.equal(fallback.id, 'ares', 'unknown character id falls back to Ares');
});

function stripComments(source: string): string {
  return source
    .replace(/\/\*[\s\S]*?\*\//g, '')
    .replace(/\/\/[^\n]*/g, '');
}

test('Avatar Home requires zero camera permission and works with camera, live-vision, and people-recognition OFF', () => {
  assert.equal(AVATAR_CAMERA_REQUIRED, false);
  for (const src of [slateSource, pickerSource, homeSource]) {
    const code = stripComments(src);
    assert.equal(/getUserMedia/i.test(code), false, 'must never call getUserMedia');
    assert.equal(/<video\b/i.test(code), false, 'must not mount camera video elements');
    assert.equal(/live[_-]?vision|people[_-]?recognition/i.test(code), false, 'must not gate on vision/recognition modules');
  }
  assert.match(homeSource, /<AvatarSlate\b/, 'overview/Home.tsx must render AvatarSlate as default Home');
  assert.match(homeSource, /export default function Home/, 'overview/Home.tsx must preserve default export');
});

test('AvatarSlate integrates Workstream G StatusRing, Vrm fallback, and CharacterPicker', () => {
  assert.match(slateSource, /from '\.\.\/voice\/StatusRing\.tsx'/);
  assert.match(slateSource, /from '\.\.\/voice\/voiceSessionStore\.ts'/);
  assert.match(slateSource, /from '\.\.\/Vrm\.tsx'/);
  assert.match(slateSource, /<StatusRing\b/);
  assert.match(slateSource, /<CharacterPicker\b/);
  assert.match(slateSource, /ProceduralPresence/);
});

test('avatar-home.css obeys Jaeger design gate: @layer, zero !important, zero raw #hex, reduced-motion & safe-area', () => {
  assert.match(cssSource, /@layer\s+components\s*\{/);
  assert.equal(/!important/i.test(cssSource), false, 'zero !important allowed');
  assert.equal(/#[0-9a-fA-F]{3,8}\b/.test(cssSource), false, 'zero raw #hex literals allowed');
  assert.match(cssSource, /prefers-reduced-motion:\s*reduce/);
  assert.match(cssSource, /safe-area-inset-/);
  assert.match(cssSource, /100dvh/);
});

test('avatarHomeClient degrades gracefully on 404 when runtime routes are not yet mounted', async () => {
  const notFoundFetch = (async () =>
    new Response(JSON.stringify({ error: 'Not found' }), {
      status: 404,
      headers: { 'Content-Type': 'application/json' },
    })) as unknown as typeof fetch;

  const startRes = await startAvatarLoop({ characterId: 'ares' }, notFoundFetch);
  assert.equal(startRes.ok, false);
  if (!startRes.ok) {
    assert.equal(startRes.unavailable, true);
    assert.equal(startRes.status, 404);
  }

  const stopRes = await stopAvatarLoop('loop-1', notFoundFetch);
  assert.equal(stopRes.ok, false);

  const charRes = await setAvatarLoopCharacter('loop-1', 'jaeger', notFoundFetch);
  assert.equal(charRes.ok, false);

  const avatars = await listRemoteAvatars(notFoundFetch);
  assert.equal(avatars, null);

  const portraits = await listLocalPortraitCharacters(notFoundFetch);
  assert.deepEqual(portraits, []);
});

test('mergeLocalPortraitCharacters enables 2D portrait presence mode for local characters', () => {
  const bundled = getBundledCharacters();
  const merged = mergeLocalPortraitCharacters(bundled, [
    { id: 'jaeger', name: 'Jaeger', role: 'Lead Portrait', portrait_url: '/v1/avatar/portraits/jaeger/image' },
    { id: 'sol', name: 'Sol', role: 'Solar Strategist', portrait_url: '/v1/avatar/portraits/sol/image' },
  ]);

  const jaeger = selectCharacterById(merged, 'jaeger');
  assert.equal(resolveEffectiveRenderMode(jaeger), 'portrait');
  assert.equal(jaeger.portraitUrl, '/v1/avatar/portraits/jaeger/image');

  const sol = selectCharacterById(merged, 'sol');
  assert.equal(sol.name, 'Sol');
  assert.equal(resolveEffectiveRenderMode(sol), 'portrait');
  assert.equal(sol.portraitUrl, '/v1/avatar/portraits/sol/image');
  assert.match(slateSource, /PortraitPresence/);
});
