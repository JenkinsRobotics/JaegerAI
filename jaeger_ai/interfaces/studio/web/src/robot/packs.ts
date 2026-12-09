// Avatar packs as the library lists them (routes/packs.py), joined with their looks (players.ts).
import { call } from './api.ts';
import type { Look } from './players.ts';

export type Pack = { pack: string; name: string; version: string; description: string; author: string; license: string; card: boolean; role?: string; default_representation?: string | null; default_profile?: string | null; traits?: {name: string; value: number}[] };
export type Shelf = Pack & { looks: Look[] };
export type Kind = 'all' | '3d' | '2d' | 'led';
export type Sort = { by: 'name' | 'version' | 'looks'; down: boolean };

export const packs = (signal?: AbortSignal) => call<Pack[]>('packs', undefined, signal);
export type PackFile = { path: string; kind: '' | 'picture' | 'video' | 'sound' | 'text' | 'model'; bytes: number };
export const packFiles = (pack: string) => call<PackFile[]>(`packs/${pack}/files`);
export const fileUrl = (pack: string, path: string) => `packs/${pack}/file?path=${encodeURIComponent(path)}`;
/** The look the Pack demo page opens next: set by a Play button on another page. */
export const DEMO_LOOK = 'demo-look';
export const cardUrl = (p: Pack) => (p.card ? `packs/${p.pack}/card` : '');
export const defaultLook = (p: Shelf) => p.looks.find(l => l.key === p.default_representation) ?? p.looks.find(l => l.body);

// A shared rig adapter can expose 2D, 3D and display looks. Include the look's
// identity until the renderer contract provides an explicit representation.
export const kindOf = (l: Look): Exclude<Kind, 'all'> => {
  if (l.adapter === 'pillbot' && l.key === 'screen') return 'led';
  const identity=`${l.key} ${l.name} ${l.adapter} ${l.format}`.toLowerCase();
  return /3d|vrm/.test(identity)?'3d':/led|bitmap|matrix/.test(identity)?'led':'2d';
};

/** One row per pack, including packs that could not be read (their only look carries the reason). */
export function shelve(rows: Pack[], looks: Look[]): Shelf[] {
  const known = new Map(rows.map(p => [p.pack, p]));
  return [...new Set([...looks.map(l => l.pack), ...rows.map(p => p.pack)])].map(name => ({
    ...(known.get(name) ?? { pack: name, name: name.replaceAll('_', ' '), version: '', description: '', author: '', license: '', card: false }),
    looks: looks.filter(l => l.pack === name),
  }));
}

export function arrange(shelf: Shelf[], find: string, kind: Kind, sort: Sort): Shelf[] {
  const words = find.trim().toLowerCase();
  const value = (p: Shelf) => (sort.by === 'looks' ? String(p.looks.length) : sort.by === 'version' ? p.version : p.name);
  return shelf
    .filter(p => !words || `${p.name} ${p.pack} ${p.author}`.toLowerCase().includes(words))
    .filter(p => kind === 'all' || p.looks.some(l => l.key && kindOf(l) === kind))
    .sort((a, b) => (value(a).localeCompare(value(b), undefined, { numeric: true }) || a.name.localeCompare(b.name)) * (sort.down ? -1 : 1));
}
