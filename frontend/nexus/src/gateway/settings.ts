// Validate before transport, including imported JSON from untrusted files.
type Check = (value: unknown) => boolean;
const flag: Check = v => typeof v === 'boolean';
const schema: Record<string, Record<string, Check>> = {
  sessions: {
    archive_days: v => typeof v === 'number' && [0, 30, 60, 90].includes(v),
    start_view: v => v === 'new' || v === 'last',
  },
  appearance: {
    theme: v => v === 'system' || v === 'dark' || v === 'light',
    font_size: v => typeof v === 'number' && Number.isInteger(v) && v >= 12 && v <= 20,
    reduced_motion: flag,
  },
  notifications: {sound: flag, desktop: flag},
};

function object(v: unknown): v is Record<string, unknown> {
  return !!v && typeof v === 'object' && !Array.isArray(v);
}

export function supportsPreferences(tab: string): boolean {
  return Object.hasOwn(schema, tab);
}

export function validPreferences(tab: string, value: unknown, partial = false): boolean {
  if (!supportsPreferences(tab) || !object(value)) return false;
  const fields = schema[tab];
  const keys = Object.keys(value);
  return keys.length > 0 && (partial || keys.length === Object.keys(fields).length) &&
    keys.every(key => Object.hasOwn(fields, key) && fields[key](value[key]));
}

export function validBackup(value: unknown): boolean {
  if (!object(value) || Object.keys(value).length !== 1 || !Object.hasOwn(value, 'preferences')) return false;
  const prefs = value.preferences;
  return object(prefs) && Object.keys(prefs).length === Object.keys(schema).length &&
    Object.entries(prefs).every(([tab, fields]) => validPreferences(tab, fields));
}
export function validUsageAnalyticsInput(value: unknown): boolean {
  if (!object(value)) return false;
  const keys = Object.keys(value);
  if (!keys.every(key => key === 'period_days' || key === 'agent_id')) return false;
  if (Object.hasOwn(value, 'period_days')) {
    const days = value.period_days;
    if (typeof days !== 'number' || !Number.isInteger(days) || days < 1 || days > 365) return false;
  }
  if (Object.hasOwn(value, 'agent_id')) {
    const agentId = value.agent_id;
    if (typeof agentId !== 'string' || !agentId.trim() || agentId.trim().length > 128) return false;
  }
  return true;
}

export function validUsageInsights(value: unknown): boolean {
  if (!object(value)) return false;
  if (value.available !== true) return false;
  const days = value.period_days;
  if (typeof days !== 'number' || !Number.isInteger(days) || days < 1 || days > 365) return false;
  if (typeof value.agent_id !== 'string' || !value.agent_id.trim()) return false;
  return object(value.totals);
}
