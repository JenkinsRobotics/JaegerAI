// Layout editor: the pure rules. The layout says which pane sits in which zone.
// Chat is the main pane; Logs and Browser can be placed in side zones. Stored in the browser only.

export type PaneId = 'chat' | 'logs' | 'browser' | 'routines' | 'terminal' | 'files' | 'review' | 'worldview';
export type ZoneId = 'main' | 'right' | 'bottom' | 'bottom2';
export type Mode = 'simple' | 'advanced';
export type Zones = Partial<Record<ZoneId, PaneId>>;
export type TemplateId = 'default' | 'basic' | 'focus' | 'terminal-deck' | 'quad' | `custom:${string}`;
export type Template = { id: TemplateId; name: string; zones: Zones; shape?: TemplateId; builtin: boolean };
export type Layout = { mode: Mode; template: TemplateId; zones: Zones; shape?: TemplateId; custom: Template[] };

export const PANE_NAMES: Record<PaneId, string> = { chat: 'Chat', logs: 'Logs', browser: 'Browser', routines: 'Routines', terminal:'Terminal', files:'Files', review:'Review', worldview:'Worldview' };

/** Built-in templates, in the order the editor lists them. `main` always holds the chat. */
export const TEMPLATES: Template[] = [
  { id: 'default', name: 'Default', builtin: true, zones: { main: 'chat', right: 'review', bottom:'terminal', bottom2:'files' } },
  { id: 'basic', name: 'Basic', builtin: true, zones: { main: 'chat' } },
  { id: 'focus', name: 'Focus', builtin: true, zones: { main: 'chat' } },
  { id: 'terminal-deck', name: 'Terminal deck', builtin: true, zones: { main: 'chat', bottom: 'terminal' } },
  { id: 'quad', name: 'Quad', builtin: true, zones: { main: 'chat', bottom: 'terminal', bottom2: 'review' } },
];

export const DEFAULT_LAYOUT: Layout = { mode: 'simple', template: 'default', zones: { main: 'chat', right: 'review', bottom:'terminal', bottom2:'files' }, custom: [] };

const KEY = 'nexus.layout.v1';
const PANES: PaneId[] = Object.keys(PANE_NAMES) as PaneId[];
const ZONES: ZoneId[] = ['main', 'right', 'bottom', 'bottom2'];

export function emptyLayout(): Layout {
  return { ...DEFAULT_LAYOUT, zones: { ...DEFAULT_LAYOUT.zones }, custom: [] };
}

/** Reads the saved layout; anything unknown or damaged falls back to the default, zone by zone. */
export function parseLayout(raw: string | null | undefined): Layout {
  const base = emptyLayout();
  if (!raw) return base;
  let data: unknown;
  try { data = JSON.parse(raw); } catch { return base; }
  if (!data || typeof data !== 'object') return base;
  const d = data as Partial<Layout>;
  const zones: Zones = {};
  if (d.zones && typeof d.zones === 'object') {
    for (const z of ZONES) {
      const p = (d.zones as Record<string, unknown>)[z];
      if (typeof p === 'string' && PANES.includes(p as PaneId) && !(z === 'main' && p !== 'chat')) zones[z] = p as PaneId;
    }
  }
  // Nothing recognisable in the saved zones means the whole layout falls back to the default.
  const recognised = Object.keys(zones).length > 0;
  if (!zones.main) zones.main = 'chat';
  // A pane may sit in one zone only; later zones lose it. The main zone always keeps the chat.
  const seen = new Set<PaneId>();
  for (const z of ZONES) {
    if (z === 'main') continue;
    const p = zones[z];
    if (!p) continue;
    if (p === 'chat') { delete zones[z]; continue; }
    if (seen.has(p)) { delete zones[z]; continue; }
    seen.add(p);
  }
  const mode: Mode = d.mode === 'advanced' ? 'advanced' : 'simple';
  const custom = Array.isArray(d.custom)
    ? d.custom.filter((t): t is Template => !!t && typeof t.id === 'string' && typeof t.name === 'string' && !!t.zones && typeof t.zones === 'object')
        .map((t) => ({ id: `custom:${t.id.replace(/^custom:/, '')}` as TemplateId, name: t.name.slice(0, 40), shape:t.shape, zones: sanitize(t.zones), builtin: false }))
    : [];
  const template: TemplateId = [...TEMPLATES, ...custom].some((t) => t.id === d.template) ? (d.template as TemplateId) : 'default';
  const legacy: Record<string,string> = {default:'logs,,',basic:'browser,,','terminal-deck':',logs,',quad:',logs,browser'};
  if(d.template && !d.shape && legacy[d.template] === [zones.right,zones.bottom,zones.bottom2].join(','))
    Object.assign(zones,{right:undefined,bottom:undefined,bottom2:undefined},TEMPLATES.find(t=>t.id===template)?.zones);
  for(const k of ZONES) if(!zones[k]) delete zones[k];
  return { mode, template, ...(d.shape ? {shape:d.shape}:{}), zones: recognised ? zones : base.zones, custom };
}

function sanitize(z: Zones): Zones {
  return parseLayout(JSON.stringify({ zones: z })).zones;
}

export function loadLayout(storage: { getItem(k: string): string | null } | null | undefined): Layout {
  try { return parseLayout(storage?.getItem(KEY) ?? null); } catch { return emptyLayout(); }
}

export function saveLayout(layout: Layout, storage: { setItem(k: string, v: string): void } | null | undefined): void {
  try { storage?.setItem(KEY, JSON.stringify(layout)); } catch { /* storage unavailable: the layout still applies for this session */ }
}

export function findTemplate(layout: Layout, id: TemplateId): Template | undefined {
  return [...TEMPLATES, ...layout.custom].find((t) => t.id === id);
}

/** Switching template or mode. The zones become the template's; a mode change keeps the arrangement. */
export function setTemplate(layout: Layout, id: TemplateId): Layout {
  const t = findTemplate(layout, id);
  return t ? { ...layout, mode: 'advanced', template: id, shape:t.shape ?? id, zones: { ...t.zones } } : layout;
}

export function setMode(layout: Layout, mode: Mode): Layout {
  return { ...layout, mode };
}

/** Dragging a pane onto a zone. The pane leaves its previous zone; dropping on the main zone is ignored unless it is the chat. */
export function movePane(layout: Layout, pane: PaneId, zone: ZoneId): Layout {
  if (!PANES.includes(pane) || !ZONES.includes(zone)) return layout;
  if (zone === 'main' || pane === 'chat') return layout;
  const zones: Zones = {};
  for (const [z, p] of Object.entries(layout.zones) as [ZoneId, PaneId][]) if (p !== pane) zones[z] = p;
  zones[zone] = pane;
  return { ...layout, mode: 'advanced', shape:'custom:grid', zones };
}

export function removePane(layout: Layout, zone: ZoneId): Layout {
  if (zone === 'main') return layout;
  const zones = { ...layout.zones };
  delete zones[zone];
  return { ...layout, zones };
}

export function customByName(layout: Layout, name: string): Template | undefined {
  const key = (value: string) => value.trim().slice(0, 40).trimEnd().replace(/\s+/g, ' ').toLowerCase();
  const wanted = key(name);
  return layout.custom.find(t => key(t.name) === wanted);
}

/** Saves the current arrangement under a name and makes it the active template. */
export function saveAsTemplate(layout: Layout, name: string, now = Date.now()): Layout {
  const clean = name.trim().slice(0, 40);
  if (!clean) return layout;
  const existing = customByName(layout, clean);
  let id: TemplateId = existing?.id ?? `custom:${now.toString(36)}`;
  if (!existing) {
    const used = new Set(layout.custom.map(t => t.id));
    for (let suffix = 1; used.has(id); suffix++) id = `custom:${now.toString(36)}-${suffix}`;
  }
  const t: Template = { id, shape:layout.shape ?? layout.template, name: clean, zones: { ...layout.zones }, builtin: false };
  const custom = existing ? layout.custom.map(item => item === existing ? t : item) : [...layout.custom, t];
  return { ...layout, template: id, shape: t.shape, custom };
}

export function deleteCustom(layout: Layout, id: TemplateId): Layout {
  if (!layout.custom.some(t => t.id === id && !t.builtin)) return layout;
  const custom = layout.custom.filter(t => t.id !== id);
  const next = layout.template === id ? setTemplate(layout, 'default') : layout;
  return { ...next, mode: layout.mode, custom };
}

/** Zones that are shown: Simple mode shows the main pane only, as Hermes's Simple mode does. */
export function visibleZones(layout: Layout): Zones {
  if (layout.mode === 'simple') return { main: 'chat' };
  const zones: Zones = { main: 'chat' };
  for (const z of ['right', 'bottom', 'bottom2'] as ZoneId[]) if (layout.zones[z]) zones[z] = layout.zones[z];
  return zones;
}

/** The boxes drawn in a template's mini diagram: [x, y, w, h] in a 100 x 64 box. */
export function diagramBoxes(zones: Zones): [number, number, number, number][] {
  const hasRight = !!zones.right, hasBottom = !!zones.bottom, hasBottom2 = !!zones.bottom2;
  const mainW = hasRight ? 58 : 100;
  const mainH = hasBottom || hasBottom2 ? 40 : 64;
  const boxes: [number, number, number, number][] = [[0, 0, mainW, mainH]];
  if (hasRight) boxes.push([64, 0, 36, mainH]);
  if (hasBottom && hasBottom2) boxes.push([0, 46, 49, 18], [51, 46, 49, 18]);
  else if (hasBottom) boxes.push([0, 46, 100, 18]);
  else if (hasBottom2) boxes.push([0, 46, 100, 18]);
  return boxes;
}