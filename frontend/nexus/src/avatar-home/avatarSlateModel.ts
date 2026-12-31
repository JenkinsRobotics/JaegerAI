// Pure state & manifest model for Workstream H (Avatar Home slate).
// Zero DOM or browser media dependencies; safe to test directly in Node.

import rawManifest from './assets/manifest.json' with { type: 'json' };

export type AvatarRenderMode = 'procedural' | 'portrait' | 'vrm';

export interface AvatarManifestCharacter {
  id: string;
  name: string;
  role: string;
  default: boolean;
  renderMode: AvatarRenderMode;
  licenseBasis: string;
  creator: string;
  vrmPath: string | null;
  portraitUrl?: string | null;
  sourceVroidPath: string | null;
  specialTermsParts: string[];
  sha256: string | null;
}

export interface LocalPortraitSummary {
  id: string;
  name: string;
  role?: string;
  portrait_url: string;
}

export interface AvatarManifest {
  schema: string;
  characters: AvatarManifestCharacter[];
}

export const AVATAR_CAMERA_REQUIRED = false as const;

export const ALLOWED_LICENSE_PATTERNS: readonly RegExp[] = [
  /\bApache-2\.0\b/i,
  /\bMIT\b/i,
  /\bBSD-[23]-Clause\b/i,
  /\bCC0-1\.0\b/i,
  /\bISC\b/i,
  /\bVRoid Studio Guidelines\b/i,
  /\bLicenseRef-VRoid-Pixiv\b/i,
];

export const DENIED_LICENSE_PATTERNS: readonly RegExp[] = [
  /\bCC[-_ ]?BY(?:[-_ ]?(?:NC|ND|SA|[0-9]+\.[0-9]+))?\b/i,
  /\b(?:A?GPL)(?:[-_ ]?[0-9.]+)?\b/i,
  /\bnon[-_ ]?commercial\b/i,
  /\bproprietary\b/i,
  /\bunknown\b/i,
  /\bunlicensed\b/i,
  /\bnoassertion\b/i,
  /\ball[-_ ]?rights[-_ ]?reserved\b/i,
];

export interface LicenseValidationResult {
  valid: boolean;
  reason?: string;
}

export function validateCharacterLicense(character: Partial<AvatarManifestCharacter>): LicenseValidationResult {
  const basis = typeof character.licenseBasis === 'string' ? character.licenseBasis.trim() : '';
  const creator = typeof character.creator === 'string' ? character.creator.trim() : '';

  if (!basis) {
    return { valid: false, reason: 'Missing licenseBasis' };
  }
  if (!creator) {
    return { valid: false, reason: 'Missing creator' };
  }
  for (const denied of DENIED_LICENSE_PATTERNS) {
    if (denied.test(basis)) {
      return { valid: false, reason: `Denied license basis: ${basis}` };
    }
  }
  const matchedAllowed = ALLOWED_LICENSE_PATTERNS.some((allowed) => allowed.test(basis));
  if (!matchedAllowed) {
    return { valid: false, reason: `Unverified license basis: ${basis}` };
  }
  if (character.renderMode === 'vrm') {
    if (!character.vrmPath || !character.vrmPath.trim()) {
      return { valid: false, reason: 'VRM character missing vrmPath' };
    }
    if (!character.sha256 || !/^[a-f0-9]{64}$/i.test(character.sha256)) {
      return { valid: false, reason: 'VRM character missing valid SHA-256 hash' };
    }
  }
  return { valid: true };
}

export function loadBundledManifest(): AvatarManifest {
  return rawManifest as unknown as AvatarManifest;
}

export function getBundledCharacters(manifest: AvatarManifest = loadBundledManifest()): AvatarManifestCharacter[] {
  return manifest.characters.filter((c) => validateCharacterLicense(c).valid);
}

export function resolveDefaultCharacter(
  characters: readonly AvatarManifestCharacter[] = getBundledCharacters(),
): AvatarManifestCharacter {
  const byFlag = characters.find((c) => c.default);
  if (byFlag) return byFlag;
  const ares = characters.find((c) => c.id === 'ares');
  if (ares) return ares;
  if (characters.length > 0) return characters[0]!;
  return {
    id: 'ares',
    name: 'Ares',
    role: 'Default Presence',
    default: true,
    renderMode: 'procedural',
    licenseBasis: 'Apache-2.0 (Jenkins Robotics original procedural presence)',
    creator: 'Jenkins Robotics',
    vrmPath: null,
    sourceVroidPath: null,
    specialTermsParts: [],
    sha256: null,
  };
}

export function selectCharacterById(
  characters: readonly AvatarManifestCharacter[],
  characterId: string,
): AvatarManifestCharacter {
  return characters.find((c) => c.id === characterId) ?? resolveDefaultCharacter(characters);
}

export function resolveEffectiveRenderMode(character: AvatarManifestCharacter): AvatarRenderMode {
  if (character.renderMode === 'vrm' && typeof character.vrmPath === 'string' && character.vrmPath.trim().length > 0) {
    return 'vrm';
  }
  if (typeof character.portraitUrl === 'string' && character.portraitUrl.trim().length > 0) {
    return 'portrait';
  }
  return 'procedural';
}

export function mergeLocalPortraitCharacters(
  bundled: readonly AvatarManifestCharacter[],
  locals: readonly LocalPortraitSummary[],
): AvatarManifestCharacter[] {
  const localById = new Map<string, LocalPortraitSummary>();
  for (const item of locals) {
    const id = item.id.trim().toLowerCase();
    if (!id || !item.portrait_url.trim()) continue;
    localById.set(id, { ...item, id });
  }

  const used = new Set<string>();
  const merged: AvatarManifestCharacter[] = bundled.map((char) => {
    const match = localById.get(char.id.toLowerCase());
    if (!match) return char;
    used.add(match.id);
    const hasVrm = char.renderMode === 'vrm' && typeof char.vrmPath === 'string' && char.vrmPath.trim().length > 0;
    return {
      ...char,
      portraitUrl: match.portrait_url,
      renderMode: hasVrm ? 'vrm' : 'portrait',
    };
  });

  const extras: AvatarManifestCharacter[] = [];
  for (const item of localById.values()) {
    if (used.has(item.id)) continue;
    extras.push({
      id: item.id,
      name: item.name.trim() || item.id,
      role: (item.role || '').trim() || '2D Portrait',
      default: false,
      renderMode: 'portrait',
      licenseBasis: 'User-owned local portrait',
      creator: 'Your library',
      vrmPath: null,
      portraitUrl: item.portrait_url,
      sourceVroidPath: null,
      specialTermsParts: [],
      sha256: null,
    });
  }
  extras.sort((a, b) => a.name.localeCompare(b.name));
  return [...merged, ...extras];
}

export function hasBundledVrm(character: AvatarManifestCharacter): boolean {
  return resolveEffectiveRenderMode(character) === 'vrm';
}
