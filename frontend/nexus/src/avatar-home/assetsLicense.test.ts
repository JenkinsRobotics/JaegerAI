import test from 'node:test';
import assert from 'node:assert/strict';
import {
  getBundledCharacters,
  loadBundledManifest,
  validateCharacterLicense,
  type AvatarManifestCharacter,
} from './avatarSlateModel.ts';

test('assets/manifest.json has valid schema and every bundled character has a verified permissive license', () => {
  const manifest = loadBundledManifest();
  assert.equal(manifest.schema, 'jaeger.avatar_home.manifest.v1');
  assert.ok(Array.isArray(manifest.characters) && manifest.characters.length > 0, 'manifest must contain characters');

  const ares = manifest.characters.find((c) => c.id === 'ares');
  assert.ok(ares, 'Ares must be present in assets/manifest.json');
  assert.equal(ares.default, true, 'Ares must be the default character');

  for (const character of manifest.characters) {
    assert.ok(typeof character.id === 'string' && character.id.length > 0, 'id required');
    assert.ok(typeof character.name === 'string' && character.name.length > 0, 'name required');
    assert.ok(typeof character.role === 'string' && character.role.length > 0, 'role required');
    assert.equal(typeof character.default, 'boolean', 'default flag must be boolean');
    assert.ok(
      character.renderMode === 'procedural' || character.renderMode === 'vrm',
      `invalid renderMode: ${String(character.renderMode)}`,
    );
    assert.ok(Array.isArray(character.specialTermsParts), 'specialTermsParts must be an array');
    assert.ok(
      character.vrmPath === null || typeof character.vrmPath === 'string',
      'vrmPath must be string or null',
    );
    assert.ok(
      character.sourceVroidPath === null || typeof character.sourceVroidPath === 'string',
      'sourceVroidPath must be string or null',
    );
    assert.ok(
      character.sha256 === null || typeof character.sha256 === 'string',
      'sha256 must be string or null',
    );

    const check = validateCharacterLicense(character);
    assert.equal(check.valid, true, `character ${character.id} failed license validation: ${check.reason ?? ''}`);
  }

  assert.equal(
    getBundledCharacters(manifest).length,
    manifest.characters.length,
    'every bundled character must pass license filtering',
  );
});

test('validateCharacterLicense rejects all denied licenses (CC-BY, GPL, AGPL, non-commercial, proprietary, unknown)', () => {
  const deniedLicenses = [
    'CC-BY-4.0',
    'CC-BY-3.0',
    'CC-BY-NC-4.0',
    'CC-BY-SA-4.0',
    'GPL-3.0',
    'AGPL-3.0',
    'non-commercial',
    'proprietary',
    'unknown',
    '',
    'unlicensed',
    'All-Rights-Reserved',
  ];

  for (const licenseBasis of deniedLicenses) {
    const candidate: AvatarManifestCharacter = {
      id: 'denied-test',
      name: 'Denied Test',
      role: 'Test',
      default: false,
      renderMode: 'procedural',
      licenseBasis,
      creator: 'Test Creator',
      vrmPath: null,
      sourceVroidPath: null,
      specialTermsParts: [],
      sha256: null,
    };
    const res = validateCharacterLicense(candidate);
    assert.equal(res.valid, false, `license "${licenseBasis}" must be rejected`);
  }
});

test('validateCharacterLicense requires vrmPath and SHA-256 for vrm renderMode entries', () => {
  const missingHash: AvatarManifestCharacter = {
    id: 'vrm-no-hash',
    name: 'VRM No Hash',
    role: 'Test',
    default: false,
    renderMode: 'vrm',
    licenseBasis: 'VRoid Studio Guidelines (Jenkins Robotics)',
    creator: 'Jenkins Robotics',
    vrmPath: '/assets/test.vrm',
    sourceVroidPath: null,
    specialTermsParts: [],
    sha256: null,
  };
  assert.equal(validateCharacterLicense(missingHash).valid, false);

  const validVrm: AvatarManifestCharacter = {
    ...missingHash,
    sha256: 'a'.repeat(64),
  };
  assert.equal(validateCharacterLicense(validVrm).valid, true);
});
