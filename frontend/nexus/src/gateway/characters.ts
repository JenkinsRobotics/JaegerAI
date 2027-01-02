import { workflowActive } from './plugin-pages.ts';
// Typed Gateway client for Character personality & embodiment profiles (/v1/characters*).
// Characters are reusable personality, voice, and visual profiles (Droid visor, 3D VRM, 2D portrait)
// kept cleanly separate from Agents (which own tools, memory, permissions, and work).

import type { Face } from '../runtime/types.ts';

export type CharacterAvatarKind = 'flat' | 'droid' | 'vrm' | 'image' | 'video';

export interface CharacterProfile {
  character_id: string;
  name: string;
  mode: 'companion' | 'roleplay' | string;
  role: string;
  personality: string;
  style: string;
  mannerisms: string[];
  backstory: string;
  first_message?: string;
  voice_id: string;
  avatar_kind: CharacterAvatarKind;
  avatar_pack?: string;
  model_url?: string;
  portrait?: string;
  tags: string[];
  source?: string;
  created_at?: number;
  updated_at?: number;
}

export interface CharactersIdentitySummary {
  ai_name: string;
  owner_name: string;
  voice_id: string;
  personality: string;
  mission: string;
}

export interface CharactersCatalogResponse {
  ok: boolean;
  active_character_id: string | null;
  identity?: CharactersIdentitySummary;
  characters: CharacterProfile[];
  moves?: string[];
  gestures?: string[];
  emotions?: string[];
}

export interface SaveCharacterPayload {
  character_id?: string;
  name: string;
  mode?: 'companion' | 'roleplay';
  role?: string;
  personality?: string;
  style?: string;
  mannerisms?: string[];
  backstory?: string;
  voice_id?: string;
  avatar_kind?: CharacterAvatarKind;
  tags?: string[];
  activate?: boolean;
}

export const DEFAULT_DROID_FACE: Face = {
  id: 'jaeger-droid',
  name: 'Jaeger',
  kind: 'flat',
  category: 'core',
  adapter: 'pillbot',
};

async function jsonRequest<T>(url: string, init?: RequestInit): Promise<T> {
  const response = await fetch(url, {
    ...init,
    cache: 'no-store',
    headers: {
      ...(init?.body ? { 'Content-Type': 'application/json' } : {}),
      ...(init?.headers ?? {}),
    },
  });
  const body = await response.json().catch(() => ({}));
  if (!response.ok || body?.ok === false) {
    throw new Error(typeof body?.error === 'string' ? body.error : `Request failed (${response.status})`);
  }
  return body as T;
}

export interface AvatarPackRecord {
  id?: string;
  pack_id?: string;
  name?: string;
  kind?: string;
  model_url?: string;
  model?: string;
  portrait?: string;
  card?: string;
  voice_id?: string;
}

export async function avatarProductionActive(signal?: AbortSignal): Promise<boolean> {
  const catalog = await jsonRequest<{ok?: boolean; plugins?: unknown}>('/v1/plugins', { signal });
  return !!catalog.ok && workflowActive(catalog.plugins, 'avatar-production');
}

export async function listAvatarPacks(signal?: AbortSignal): Promise<AvatarPackRecord[]> {
  if (!await avatarProductionActive(signal)) return [];
  const [res, library] = await Promise.all([
    jsonRequest<{ packs?: AvatarPackRecord[] }>('/v1/avatars/packs', { signal }).catch(() => ({ packs: [] })),
    jsonRequest<{ assets?: { sha256: string; name: string }[] }>('/v1/avatars/assets', { signal }).catch(() => ({ assets: [] })),
  ]);
  const packs = Array.isArray(res.packs) ? res.packs.slice() : [];
  const models = new Set(packs.map(p => p.model_url || p.model));
  for (const asset of Array.isArray(library.assets) ? library.assets : []) {
    if (!/^[0-9a-f]{64}$/.test(asset?.sha256) || !/\.vrm$/i.test(asset.name)) continue;
    const url = '/v1/avatars/assets/' + asset.sha256 + '/file';
    if (models.has(url)) continue;
    packs.push({ id: asset.sha256, name: asset.name.replace(/\.vrm$/i, ''), kind: 'vrm', model_url: url });
    models.add(url);
  }
  return packs;
}

/** Convert a discovered 3D VRM pack from /v1/avatars/packs into a Stage Face. */
export function avatarPackToFace(pack: AvatarPackRecord): Face | null {
  const model = (pack.model_url || pack.model || '').trim();
  if (!model) return null;
  const id = (pack.pack_id || pack.id || pack.name || 'vrm-pack').trim();
  const name = (pack.name || id).trim();
  return {
    id,
    name,
    kind: 'vrm',
    category: 'vrm',
    model,
    card: pack.portrait || pack.card || undefined,
    voice: pack.voice_id || undefined,
  };
}

export async function listCharacters(signal?: AbortSignal): Promise<CharactersCatalogResponse> {
  return jsonRequest<CharactersCatalogResponse>('/v1/characters', { signal });
}

export async function saveCharacter(
  payload: SaveCharacterPayload,
): Promise<{ ok: boolean; character: CharacterProfile; active_character_id: string | null }> {
  return jsonRequest('/v1/characters', {
    method: 'POST',
    body: JSON.stringify(payload),
  });
}

export async function activateCharacter(
  characterId: string | null,
): Promise<{ ok: boolean; active_character_id: string | null; character?: CharacterProfile | null }> {
  const target = characterId && characterId.trim() ? characterId.trim() : 'default';
  return jsonRequest(`/v1/characters/${encodeURIComponent(target)}/activate`, {
    method: 'POST',
    body: JSON.stringify({}),
  });
}

export async function deleteCharacter(
  characterId: string,
): Promise<{ ok: boolean; deleted: boolean; character_id: string }> {
  return jsonRequest(`/v1/characters/${encodeURIComponent(characterId)}`, {
    method: 'DELETE',
  });
}

export async function attachCharacterVrm(
  characterId: string,
  payload: { filename: string; vrm_base64: string },
): Promise<{ ok: boolean; character: CharacterProfile; model_url: string }> {
  return jsonRequest(`/v1/characters/${encodeURIComponent(characterId)}/vrm`, {
    method: 'POST',
    body: JSON.stringify(payload),
  });
}

export async function attachCharacterPortrait(
  characterId: string,
  payload: { filename: string; image_base64: string },
): Promise<{ ok: boolean; character: CharacterProfile; portrait_url: string }> {
  return jsonRequest(`/v1/characters/${encodeURIComponent(characterId)}/portrait`, {
    method: 'POST',
    body: JSON.stringify(payload),
  });
}

export async function triggerAvatarPerform(payload: {
  emotion?: string;
  gesture?: string;
  move?: string;
}): Promise<{ ok: boolean }> {
  return jsonRequest('/v1/avatar/perform', {
    method: 'POST',
    body: JSON.stringify(payload),
  });
}

/** Resolve the currently active character from a catalog response, or null when using default Jaeger. */
export function resolveActiveCharacter(catalog: CharactersCatalogResponse | null | undefined): CharacterProfile | null {
  if (!catalog?.active_character_id) return null;
  return catalog.characters.find((c) => c.character_id === catalog.active_character_id) ?? null;
}

/** Map a CharacterProfile (or default identity) into the Face descriptor consumed by Stage.tsx. */
export function characterToFace(
  character: CharacterProfile | null | undefined,
  fallbackName = 'Jaeger',
): Face {
  if (!character) {
    return { ...DEFAULT_DROID_FACE, name: fallbackName.trim() || 'Jaeger' };
  }
  const id = character.character_id || 'jaeger-droid';
  const name = character.name?.trim() || fallbackName || 'Jaeger';
  const voice = character.voice_id || undefined;

  if (character.avatar_kind === 'vrm' && character.model_url) {
    return {
      id,
      name,
      kind: 'vrm',
      category: 'vrm',
      model: character.model_url,
      card: character.portrait || undefined,
      voice,
    };
  }
  if ((character.avatar_kind === 'image' || character.avatar_kind === 'video') && character.portrait) {
    return {
      id,
      name,
      kind: character.avatar_kind === 'video' ? 'video' : 'image',
      category: 'living',
      card: character.portrait,
      voice,
    };
  }
  return {
    id,
    name,
    kind: 'flat',
    category: 'core',
    adapter: 'pillbot',
    voice,
  };
}

/** Human-readable visual badge for a character profile. */
export function characterVisualLabel(character: CharacterProfile): string {
  if (character.avatar_kind === 'vrm' && character.model_url) return '3D VRM';
  if (character.avatar_kind === 'vrm') return '3D VRM (upload .vrm)';
  if (character.avatar_kind === 'image' && character.portrait) return '2D Portrait';
  if (character.avatar_kind === 'video') return 'Living Video';
  return 'Droid Face';
}

export function readFileAsBase64(file: File): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onerror = () => reject(new Error('Failed to read selected file.'));
    reader.onload = () => {
      const result = typeof reader.result === 'string' ? reader.result : '';
      resolve(result);
    };
    reader.readAsDataURL(file);
  });
}
