import type { Action } from './behavior.ts';

export type RenderStyle = 'standard' | 'pixel' | 'illustrated' | 'sprites';
export const HQ_ART = './office/hq-floorplan.jpg';

const ORIGINAL = {
  chief: './office/room-chief.jpg',
  coder: './office/room-coder.jpg',
  ops: './office/room-ops.jpg',
  researcher: './office/room-researcher.jpg',
  creator: './office/room-creator.jpg',
} as const;
type Character = keyof typeof ORIGINAL;
const READING: Record<Character, string> = {
  chief: './office/frames/chief-reading.jpg',
  coder: './office/frames/coder-reading.jpg',
  ops: './office/frames/ops-reading.jpg',
  researcher: './office/frames/researcher-reading.jpg',
  creator: './office/frames/creator-reading.jpg',
};

export function renderStyleOf(value: string | null): RenderStyle {
  return value === 'pixel' || value === 'illustrated' || value === 'sprites' ? value : 'standard';
}

export function illustrationFor(botId: string, action: Action) {
  const id = botId === 'jaeger' ? 'chief' : botId;
  const role = Object.hasOwn(ORIGINAL, id) ? id as Character : undefined;
  const original = role ? ORIGINAL[role] : HQ_ART;
  if (role && action === 'researching') return { src: READING[role], original, frame: 'reading' };
  if (role === 'chief' && action === 'dreaming') return { src: './office/frames/chief-dreaming.jpg', original, frame: 'dreaming' };
  if (role === 'ops' && action === 'typing') return { src: './office/frames/ops-working.jpg', original, frame: 'working' };
  return { src: original, original, frame: role && action === 'typing' ? 'working' : 'original' };
}
