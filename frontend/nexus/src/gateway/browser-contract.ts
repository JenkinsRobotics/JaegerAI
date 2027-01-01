import { isRecord, num, text, toStringList } from './wire-values.ts';

export const browserActions = ['pause', 'resume', 'select', 'back', 'forward', 'reload', 'resize', 'open', 'observe', 'scroll', 'screenshot', 'click', 'type'] as const;
export type BrowserActionName = typeof browserActions[number];
export type BrowserScrollDirection = 'up' | 'down';

export interface BrowserWorkerStatus {
  mode: string;
  running: boolean;
  port: number | null;
  pid?: number | null;
  raw?: Record<string, unknown>;
}

export interface BrowserGrantRecord {
  selected?: boolean;
  opened?: boolean;
  paused?: boolean;
  session_id?: string;
  url: string;
  origin: string;
  page_id: string;
  interactive: boolean;
  expires_in_s: number;
}

export interface BrowserSessionStatus {
  session_id: string;
  stopped: boolean;
  in_flight: number;
  total_grants_used: number;
  max_total_grants: number;
  max_active_grants: number;
  grant_ttl_s: number;
  active_grants: BrowserGrantRecord[];
}

export interface BrowserStatusResult {
  local_only: boolean;
  worker: BrowserWorkerStatus;
  session?: BrowserSessionStatus;
}

export interface BrowserGrantInput {
  url: string;
  interactive?: boolean;
}

export interface BrowserActionInput {
  action: BrowserActionName;
  page_id?: string;
  direction?: BrowserScrollDirection | '390x844' | '540x720' | '720x540' | '1280x800' | '1440x900';
  selector?: string;
  element?: number;
  text?: string;
}

export interface BrowserSnapshotHeading {
  level: string;
  text: string;
}

export interface BrowserActionResult {
  page_id?: string;
  viewport?: { width: number; height: number };
  elements?: Array<{ index: number; tag: string; text: string }>;
  ok: boolean;
  action?: string;
  url?: string;
  origin?: string;
  title?: string;
  text?: string;
  headings?: BrowserSnapshotHeading[];
  mime?: string;
  png_base64?: string;
  bytes?: number;
  untrusted?: boolean;
  note?: string;
}

export interface BrowserRevokeResult {
  session_id: string;
  page_id: string;
  origin: string;
  closed: boolean;
}

export interface BrowserStopResult {
  session_id: string;
  stopped: boolean;
  closed_pages: string[];
}

export function toBrowserWorkerStatus(raw: unknown): BrowserWorkerStatus {
  const r = isRecord(raw) ? raw : {};
  const port = num(r.port);
  const pid = num(r.pid);
  const result: BrowserWorkerStatus = {
    mode: text(r.mode) || 'unknown',
    running: r.running === true,
    port: port !== null ? port : null,
  };
  if (pid !== null) result.pid = pid;
  if (isRecord(raw)) result.raw = raw;
  return result;
}

export function toBrowserGrantRecord(raw: unknown): BrowserGrantRecord | null {
  if (!isRecord(raw)) return null;
  const pageId = text(raw.page_id).trim();
  const url = text(raw.url).trim();
  if (!pageId || !url) return null;
  const rec: BrowserGrantRecord = {
    ...(typeof raw.paused === 'boolean' ? {paused: raw.paused} : {}),
    ...(typeof raw.opened === 'boolean' ? {opened: raw.opened} : {}),
    ...(typeof raw.selected === 'boolean' ? {selected: raw.selected} : {}),
    url,
    origin: text(raw.origin).trim(),
    page_id: pageId,
    interactive: raw.interactive === true,
    expires_in_s: num(raw.expires_in_s) ?? 0,
  };
  const sid = text(raw.session_id).trim();
  if (sid) rec.session_id = sid;
  return rec;
}

export function toBrowserSessionStatus(raw: unknown): BrowserSessionStatus | null {
  if (!isRecord(raw)) return null;
  const sid = text(raw.session_id).trim();
  if (!sid) return null;
  const activeGrants = (Array.isArray(raw.active_grants) ? raw.active_grants : [])
    .map(toBrowserGrantRecord)
    .filter((g): g is BrowserGrantRecord => g !== null);
  return {
    session_id: sid,
    stopped: raw.stopped === true,
    in_flight: num(raw.in_flight) ?? 0,
    total_grants_used: num(raw.total_grants_used) ?? 0,
    max_total_grants: num(raw.max_total_grants) ?? 20,
    max_active_grants: num(raw.max_active_grants) ?? 4,
    grant_ttl_s: num(raw.grant_ttl_s) ?? 600,
    active_grants: activeGrants,
  };
}

export function toBrowserActionResult(raw: unknown): BrowserActionResult {
  const r = isRecord(raw) ? raw : {};
  const headings: BrowserSnapshotHeading[] | undefined = Array.isArray(r.headings)
    ? r.headings
        .filter(isRecord)
        .map((h) => ({ level: text(h.level), text: text(h.text) }))
    : undefined;
  const out: BrowserActionResult = {
    ok: isRecord(raw) && r.ok !== false,
  };
  if (typeof r.page_id === 'string') out.page_id = r.page_id;
  if (isRecord(r.viewport)) {
    const width = num(r.viewport.width), height = num(r.viewport.height);
    if (width && height) out.viewport = {width, height};
  }
  if (Array.isArray(r.elements)) out.elements = r.elements.slice(0, 80).filter(isRecord)
    .filter(el => Number.isSafeInteger(el.index))
    .map(el => ({index: Number(el.index), tag: text(el.tag), text: text(el.text).slice(0, 120)}));
  if (typeof r.action === 'string') out.action = r.action;
  if (typeof r.url === 'string') out.url = r.url;
  if (typeof r.origin === 'string') out.origin = r.origin;
  if (typeof r.title === 'string') out.title = r.title;
  if (typeof r.text === 'string') out.text = r.text;
  if (headings) out.headings = headings;
  if (typeof r.mime === 'string') out.mime = r.mime;
  if (typeof r.png_base64 === 'string') out.png_base64 = r.png_base64;
  const bytes = num(r.bytes);
  if (bytes !== null) out.bytes = bytes;
  if (typeof r.untrusted === 'boolean') out.untrusted = r.untrusted;
  if (typeof r.note === 'string') out.note = r.note;
  return out;
}

export function toBrowserRevokeResult(raw: unknown): BrowserRevokeResult | null {
  if (!isRecord(raw)) return null;
  const sid = text(raw.session_id).trim();
  const pid = text(raw.page_id).trim();
  if (!sid || !pid) return null;
  return {
    session_id: sid,
    page_id: pid,
    origin: text(raw.origin).trim(),
    closed: raw.closed === true,
  };
}

export function toBrowserStopResult(raw: unknown): BrowserStopResult | null {
  if (!isRecord(raw)) return null;
  const sid = text(raw.session_id).trim();
  if (!sid) return null;
  return {
    session_id: sid,
    stopped: raw.stopped !== false,
    closed_pages: toStringList(raw.closed_pages),
  };
}
