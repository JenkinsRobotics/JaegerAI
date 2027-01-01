// Validate before transport, including imported JSON from untrusted files.
type Check = (value: unknown) => boolean;
const flag: Check = v => typeof v === 'boolean';
const schema: Record<string, Record<string, Check>> = {
  sessions: {
    archive_days: v => typeof v === 'number' && [0, 1, 3, 7, 30, 60, 90].includes(v),
    idle_hide_hours: v => typeof v === 'number' && [0, 12, 24, 48, 168].includes(v),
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

const SENSITIVE_PLUGIN_KEY = /password|secret|token|credential|api[_-]?key|private[_-]?key|authorization/i;

function hasSensitivePluginKey(value: unknown): boolean {
  if (!value || typeof value !== 'object') return false;
  if (Array.isArray(value)) return value.some(hasSensitivePluginKey);
  return Object.entries(value as Record<string, unknown>).some(
    ([k, v]) => SENSITIVE_PLUGIN_KEY.test(k) || hasSensitivePluginKey(v),
  );
}

export function validPluginActionInput(action: string, value: unknown): boolean {
  if (!object(value)) return false;
  if (action === 'manage') {
    return Object.keys(value).every(k => k === 'profile' && typeof value[k] === 'string');
  }
  if (action === 'profile') {
    return typeof value.profile === 'string' && value.profile.trim().length > 0 && value.profile.trim().length <= 64 &&
      Object.keys(value).every(k => k === 'profile');
  }
  if (action === 'settings') {
    if (typeof value.key !== 'string' || !value.key.trim() || value.key.trim().length > 128) return false;
    if (!object(value.values) || hasSensitivePluginKey(value.values)) return false;
    return Object.keys(value).every(k =>
      k === 'key' || k === 'values' ||
      ((k === 'profile' || k === 'page') && typeof value[k] === 'string'),
    );
  }
  return false;
}

export function validPluginSettingsResult(action: string | null, value: unknown): boolean {
  if (!object(value)) return false;
  if (action === 'manage') {
    return value.tab === 'integrations' || value.tab === 'tools';
  }
  if (action === 'settings') {
    const plugin = value.plugin;
    return object(plugin) && (
      (typeof plugin.id === 'string' && plugin.id.trim().length > 0) ||
      (typeof plugin.key === 'string' && plugin.key.trim().length > 0)
    );
  }
  const entries = value.plugins ?? value.entries;
  if (!Array.isArray(entries) || !entries.every(entry =>
    object(entry) && (
      (typeof entry.id === 'string' && entry.id.trim().length > 0) ||
      (typeof entry.key === 'string' && entry.key.trim().length > 0)
    ),
  )) return false;
  if (Object.hasOwn(value, 'profile') && typeof value.profile !== 'string') return false;
  if (Object.hasOwn(value, 'profiles') && (!Array.isArray(value.profiles) || !value.profiles.every(p => typeof p === 'string'))) return false;
  if (Object.hasOwn(value, 'catalog_count') && (typeof value.catalog_count !== 'number' || !Number.isInteger(value.catalog_count) || value.catalog_count < 0)) return false;
  return true;
}

const ULTRA_ACTIONS = new Set(['ultra_start','ultra_status','ultra_cancel','ultra_logout','ultra_balance']);
const PROVIDER_ACTIONS = new Set([
  ...ULTRA_ACTIONS,
  'connect',
  'disconnect',
  'sign_out',
  'manage_key',
  'add_endpoint',
  'edit_endpoint',
  'delete_endpoint',
]);

export function validProvidersActionInput(action: string, value: unknown): boolean {
  if (!PROVIDER_ACTIONS.has(action) || !object(value) || hasSensitivePluginKey(value)) return false;
  const keys = Object.keys(value);
  if (ULTRA_ACTIONS.has(action)) return keys.length === 1 && value.provider === 'google-ai-ultra';
  if (value.provider === 'google-ai-ultra') return false;
  if (action === 'connect' || action === 'disconnect' || action === 'sign_out' || action === 'manage_key') {
    return keys.length === 1 && keys[0] === 'provider' && typeof value.provider === 'string' && value.provider.trim().length > 0 && value.provider.trim().length <= 64;
  }
  if (action === 'delete_endpoint') {
    return keys.length === 1 && keys[0] === 'id' && typeof value.id === 'string' && value.id.trim().length > 0 && value.id.trim().length <= 64;
  }
  const allowed = new Set(['id', 'name', 'base_url', 'provider', 'enabled']);
  if (!keys.every(k => allowed.has(k))) return false;
  if (action === 'edit_endpoint' && (typeof value.id !== 'string' || !value.id.trim())) return false;
  if (Object.hasOwn(value, 'enabled') && typeof value.enabled !== 'boolean') return false;
  return (['id', 'name', 'base_url', 'provider'] as const).every(k => !Object.hasOwn(value, k) || typeof value[k] === 'string');
}

export function validProvidersSettingsResult(action: string | null, value: unknown): boolean {
  if (!object(value) || hasSensitivePluginKey(value)) return false;
  if (value.ok !== true) return false;
  if (action !== null) {
    if (value.action !== action || !PROVIDER_ACTIONS.has(action)) return false;
    if (ULTRA_ACTIONS.has(action)) {
      if (value.provider !== 'google-ai-ultra' || typeof value.phase !== 'string' ||
          !Object.keys(value).every(k => ['ok','action','phase','provider','sign_in_url'].includes(k))) return false;
      if (value.sign_in_url === undefined) return action !== 'ultra_start' || value.phase !== 'pending';
      if (action !== 'ultra_start' || value.phase !== 'pending' || typeof value.sign_in_url !== 'string') return false;
      try {
        const url = new URL(value.sign_in_url);
        const q = url.searchParams;
        const fields = ['scope','redirect_uri','client_id','response_type','state','code_challenge',
          'code_challenge_method','access_type','prompt','nonce'];
        return url.origin === 'https://accounts.google.com' && url.pathname === '/o/oauth2/v2/auth'
          && !url.username && !url.password && !url.hash && q.size === fields.length && fields.every(k => q.get(k))
          && q.get('scope') === 'openid email profile https://www.googleapis.com/auth/generative-language.peruserquota'
          && q.get('code_challenge_method') === 'S256' && q.get('response_type') === 'code'
          && q.get('access_type') === 'offline' && q.get('prompt') === 'consent'
          && (q.get('redirect_uri') === 'http://127.0.0.1:8080'
            || /^http:\/\/127\.0\.0\.1:\d+\/oauth2callback$/.test(q.get('redirect_uri') || ''));
      } catch { return false; }
    }
    return !Object.hasOwn(value, 'endpoints') || Array.isArray(value.endpoints);
  }
  return Array.isArray(value.providers) && Array.isArray(value.endpoints) &&
    value.providers.every(p => object(p) && typeof p.id === 'string' && p.id.trim().length > 0);
}
