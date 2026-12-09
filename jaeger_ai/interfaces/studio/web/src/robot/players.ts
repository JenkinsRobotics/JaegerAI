// Looks and virtual players, through the screen's own server (interfaces/screen/player_routes.py).
export type Look = { pack: string; key: string; name: string; format: string; adapter: string; playable: boolean; body: boolean; reason: string };
export type Offers = { emotions: string[]; reactions: string[]; actions: string[]; clips?: Record<string, unknown> };
export type Player = { id: string; look: string; size: number; fps: number; viewer: string; status: string; offers: Offers };

import { call, Refused } from './api.ts';
export { Refused };

export const looks = (signal?: AbortSignal) => call<Look[]>('looks', undefined, signal);
export const players = () => call<Player[]>('players');
export const openPlayer = (look: string, size: number, fps = 30) => call<Player>('players', { look, size, fps });
export const control = (id: string, op: string, value?: unknown) => call<{ ok: boolean; error?: string }>(`players/${id}/control`, { op, value });
export const closePlayer = (id: string) => call<object>(`players/${id}/close`, {});
/** The player in a window of its own: the app's when it has windows, otherwise a browser window. */
export async function popOut(player: Player): Promise<void> {
  const { native } = await call<{ native: boolean }>(`players/${player.id}/popout`, {});
  if (!native) window.open(player.viewer, `mochi-${player.id}`, `popup,width=${Math.max(360, player.size + 40)},height=${Math.max(400, player.size + 80)}`);
}
