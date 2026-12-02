// Virtual displays: windows onto the avatar the agent wears, kept on this device. Each is a name and a size; they
// all read the avatar's one stream and none of them changes it.
export type VirtualDisplay = { id: string; name: string; size: number };
export const SIZES = [256, 512, 1024];
const KEY = 'virtual-displays';

export function load(): VirtualDisplay[] {
  try {
    const rows = JSON.parse(localStorage.getItem(KEY) ?? '[]');
    return Array.isArray(rows) ? rows.filter(r => r && typeof r.id === 'string' && typeof r.name === 'string' && SIZES.includes(r.size)) : [];
  } catch { return []; }
}
export function save(rows: VirtualDisplay[]): VirtualDisplay[] { localStorage.setItem(KEY, JSON.stringify(rows)); return rows; }
export const added = (rows: VirtualDisplay[], size: number): VirtualDisplay[] => {
  const number = Math.max(0, ...rows.map(r => +(r.name.match(/^Display (\d+)$/)?.[1] ?? 0))) + 1;
  return [...rows, { id: `d${crypto.randomUUID().replaceAll('-', '').slice(0, 23)}`, name: `Display ${number}`, size }];
};

// The desktop app opens display windows itself (ui/display_windows.py); in a browser they are browser windows.
type Desk = { open_display: (id: string, name: string, size: number) => Promise<boolean>; close_display: (id: string) => Promise<boolean>; open_displays: () => Promise<string[]>;
  display_startup: (id: string, on: boolean, name: string, size: number) => Promise<string[]>; startup_displays: () => Promise<string[]> };
const desk = () => (window as unknown as { pywebview?: { api?: Partial<Desk> } }).pywebview?.api;
const browserWindows = new Map<string, Window>();

/** The display in a window of its own: it shows the avatar and stays when the main window is closed. */
export async function popOut(d: VirtualDisplay): Promise<void> {
  const api = desk();
  if (api?.open_display) {
    if (!await api.open_display(d.id, d.name, d.size)) throw new Error('The display window could not be opened.');
  } else {
    const popup = window.open(`/?surface=display&id=${encodeURIComponent(d.id)}`, `jaeger-display-${d.id}`, `popup,width=${Math.min(d.size, 900)},height=${Math.min(d.size, 900)}`);
    if (!popup) throw new Error('Allow pop-up windows to open this display.');
    browserWindows.set(d.id, popup);
  }
}
export async function closeWindow(id: string): Promise<void> {
  const api = desk();
  if (api?.close_display) {
    await api.close_display(id); // False means it was already closed.
  } else {
    browserWindows.get(id)?.close();
    browserWindows.delete(id);
  }
}
/** Native windows, or browser windows opened from this page's lifetime. */
export const openWindows = (): Promise<string[]> => desk()?.open_displays?.() ?? Promise.resolve([...browserWindows].filter(([, w]) => !w.closed).map(([id]) => id));

/** Whether this is the desktop app, which can open displays itself at startup. */
export const canStartUp = () => Boolean(desk()?.display_startup);
/** The displays that open when the app starts, each where it was last left. */
export const startupDisplays = (): Promise<string[]> => desk()?.startup_displays?.().catch(() => []) ?? Promise.resolve([]);
export const setStartup = (d: VirtualDisplay, on: boolean): Promise<string[]> => desk()?.display_startup?.(d.id, on, d.name, d.size) ?? Promise.resolve([]);

/** The avatar view's pop-out: the display named "Avatar window", made on first use, in a window. */
export async function popOutAvatar(): Promise<void> {
  let rows = load(), mine = rows.find(r => r.id === 'avatar');
  if (!mine) { mine = { id: 'avatar', name: 'Avatar window', size: 512 }; rows = save([...rows, mine]); }
  await popOut(mine);
}
