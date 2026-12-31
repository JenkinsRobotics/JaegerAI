import test from 'node:test';
import assert from 'node:assert/strict';
import {
  characterToFace,
  characterVisualLabel,
  resolveActiveCharacter,
  type CharacterProfile,
  type CharactersCatalogResponse,
} from './characters.ts';

function makeCard(overrides: Partial<CharacterProfile> = {}): CharacterProfile {
  return {
    character_id: 'ares',
    name: 'Ares',
    mode: 'companion',
    role: 'Engineering partner',
    personality: 'Direct and warm',
    style: 'Concise',
    mannerisms: [],
    backstory: '',
    voice_id: 'am_adam',
    avatar_kind: 'droid',
    tags: [],
    ...overrides,
  };
}

test('characterToFace falls back to PillBot Droid Face when no character is active', () => {
  const face = characterToFace(null, 'Jaeger');
  assert.equal(face.kind, 'flat');
  assert.equal(face.adapter, 'pillbot');
  assert.equal(face.name, 'Jaeger');
});

test('characterToFace maps VRM character with model_url to vrm face', () => {
  const card = makeCard({ avatar_kind: 'vrm', model_url: '/avatars/ares/ares.vrm' });
  const face = characterToFace(card);
  assert.equal(face.kind, 'vrm');
  assert.equal(face.model, '/avatars/ares/ares.vrm');
  assert.equal(face.voice, 'am_adam');
  assert.equal(characterVisualLabel(card), '3D VRM');
});

test('characterToFace safely falls back to Droid Face if VRM has no uploaded model yet', () => {
  const card = makeCard({ avatar_kind: 'vrm', model_url: '' });
  const face = characterToFace(card);
  assert.equal(face.kind, 'flat');
  assert.equal(face.adapter, 'pillbot');
  assert.equal(characterVisualLabel(card), '3D VRM (upload .vrm)');
});

test('characterToFace maps 2D portrait character to image face', () => {
  const card = makeCard({ avatar_kind: 'image', portrait: '/avatars/ares/portrait.png' });
  const face = characterToFace(card);
  assert.equal(face.kind, 'image');
  assert.equal(face.card, '/avatars/ares/portrait.png');
  assert.equal(characterVisualLabel(card), '2D Portrait');
});

test('resolveActiveCharacter finds active profile or returns null for default', () => {
  const ares = makeCard();
  const catalog: CharactersCatalogResponse = {
    ok: true,
    active_character_id: 'ares',
    characters: [ares],
  };
  assert.equal(resolveActiveCharacter(catalog)?.character_id, 'ares');
  assert.equal(resolveActiveCharacter({ ...catalog, active_character_id: null }), null);
});
