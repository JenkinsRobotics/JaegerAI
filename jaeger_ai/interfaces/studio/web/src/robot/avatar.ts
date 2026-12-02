// The avatar on stage and the app's settings, through the screen's own server (interfaces/screen/avatar_routes.py).
import type { Offers } from './players.ts';

export type Stream = { width: number; height: number; fps: number; gpu?: string };
export type Avatar = { name: string; look: string; offers: Offers; status: string; stream: Stream | null;
  state: { emotion?: string; reaction?: string; act?: string; speaking?: boolean; jaw?: number; gaze?: number[] } };
export type Panel = { width: number; height: number; fps: number; brightness: number; gamma: number; order: string; rotate: number; flip: boolean };
export type Settings = { player: { avatar?: string }; stream: Partial<Stream>; players: { most?: number }; panel: Panel };
export type SettingsReply = { settings: Settings; active_avatar?: string; selected_avatar?: string; selected_profile?: string; default_avatar?: string; default_profile?: string; restart: string[]; error?: string };

const json = (r: Response) => r.json();
export const avatar = (): Promise<Avatar | null> => fetch('avatar').then(r => (r.ok ? r.json() : null), () => null);
export const tell = (op: string, value?: unknown): Promise<{ ok: boolean; error?: string }> =>
  fetch('avatar/control', { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-Jaeger-Request': '1' }, body: JSON.stringify({ op, value }) }).then(json, () => ({ ok: false, error: 'Jaeger AI is not answering.' }));
export const settings = (): Promise<SettingsReply> => fetch('settings').then(json);
/** Change settings; the reply carries `error` (the app's own sentence) when a value was refused. */
export const saveSettings = (changes: object): Promise<SettingsReply> => fetch('settings', { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-Jaeger-Request': '1' }, body: JSON.stringify(changes) }).then(json);
