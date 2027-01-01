// Typed API adapter for Settings agent-config surfaces: tools, skills, execution mode, and authorized settings.
// Payload shapes read from packages/jaeger-gateway/src/jaeger_gateway/:
//  - GET  /v1/tools/catalog        -> {sources: [{path, label}], slash_commands: [{name, usage?, description?, category?, surface}]}
//                                    (routes_tools_skills.py:60-61, tool_workspace.py:60-85)
//  - GET  /v1/tools                -> {ok, tools: [...], count}
//  - GET  /v1/skills/importers     -> {ok, sources: [{source, path, docs, skill_count}], count}
//                                    (routes_tools_skills.py:130-133, jaeger_skills/importer.py:73-90)
//  - POST /v1/skills/import        -> body {source, dry_run} (routes_tools_skills.py:135-143)
//  - GET  /v1/execution-mode       -> {ok, autonomy_mode, elevated, modes: [{id, label, description, disabled?}]}
//                                    (runtime_modules/execution_mode_service.py:96-127)
//  - PUT  /v1/execution-mode       -> body {autonomy_mode} (routes_tools_skills.py:335-348, routes_helpers.py:89-99)
//  - GET/PUT /v1/authorized/settings -> {ok, settings: {direct_chat, owner_autonomy}}
//                                    (routes_tools_skills.py:304-326, authorized_tasks.py:186-193)

export type AutonomyMode = 'ask_on_write' | 'auto_accept_edits' | 'workspace_sandbox' | 'full_access';

export const AUTONOMY_MODES: readonly AutonomyMode[] = [
  'ask_on_write',
  'auto_accept_edits',
  'workspace_sandbox',
  'full_access',
];

export const DEFAULT_EXECUTION_MODE_OPTIONS: readonly ExecutionModeOption[] = [
  { id: 'ask_on_write', label: 'Ask for approval', description: 'Always ask before editing files, running commands, or sending externally.' },
  { id: 'auto_accept_edits', label: 'Auto-approve edits', description: 'Approve workspace file edits automatically; ask for shell commands and external actions.' },
  { id: 'workspace_sandbox', label: 'Auto-approve workspace', description: 'Allow routine edits and commands in the workspace sandbox. Ask when needed.' },
  { id: 'full_access', label: 'Full access', description: 'Run commands, edits, and local work without nagging (hard safety floor still holds).' },
];

export function resolveExecutionModeOptions(serverModes?: readonly ExecutionModeOption[]): ExecutionModeOption[] {
  const valid = new Set<string>(AUTONOMY_MODES);
  const byId = new Map(DEFAULT_EXECUTION_MODE_OPTIONS.map((m) => [m.id, m]));
  if (serverModes) {
    const filtered = serverModes
      .filter((m) => valid.has(m.id))
      .map((m) => {
        const fb = byId.get(m.id);
        return {
          id: m.id,
          label: m.label || fb?.label || m.id,
          description: m.description || fb?.description || '',
          disabled: Boolean(m.disabled),
        };
      });
    return filtered;
  }
  return DEFAULT_EXECUTION_MODE_OPTIONS.map((m) => ({ ...m }));
}

export interface ToolCatalogEntry {
  name: string;
  description?: string;
  category?: string;
  source?: string;
  read_only?: boolean;
  enabled?: boolean;
  /** Where this row came from: workspace tool source, slash command, or registered tool. */
  kind?: 'source' | 'slash_command' | 'tool';
}

export interface SkillCatalogEntry {
  id: string;
  name: string;
  description?: string;
  source?: string;
  enabled?: boolean;
  path?: string;
}

export interface SkillImporterEntry {
  /** Importer source key, sent back as {source} to POST /v1/skills/import. */
  id: string;
  source: string;
  label?: string;
  description?: string;
  path?: string;
  docs?: string[];
  skill_count?: number;
  available?: boolean;
}

export interface ExecutionModeOption {
  id: string;
  label?: string;
  description?: string;
  disabled?: boolean;
}

export interface ExecutionModeConfig {
  /** Canonical AutonomyMode value from data.autonomy_mode. */
  mode: string;
  autonomy_mode: string;
  elevated?: boolean;
  options?: ExecutionModeOption[];
}

export interface AuthorizedSettingsConfig {
  direct_chat: boolean;
  owner_autonomy: boolean;
}

async function cfgReq<T>(path: string, init?: RequestInit, fetchImpl: typeof fetch = fetch): Promise<T> {
  const res = await fetchImpl(path, {
    ...init,
    cache: 'no-store',
    headers: {
      'Content-Type': 'application/json',
      ...(init?.headers ?? {}),
    },
  });
  const body = (await res.json().catch(() => ({}))) as Record<string, unknown>;
  if (!res.ok || body.ok === false) {
    throw new Error(typeof body.error === 'string' ? body.error : 'Agent config request failed (' + res.status + ')');
  }
  return body as T;
}

function rec(value: unknown): Record<string, unknown> {
  return value && typeof value === 'object' && !Array.isArray(value) ? (value as Record<string, unknown>) : {};
}

function str(value: unknown): string {
  return typeof value === 'string' ? value : '';
}

export async function listToolsCatalog(fetchImpl?: typeof fetch): Promise<ToolCatalogEntry[]> {
  const data = await cfgReq<{ sources?: unknown[]; slash_commands?: unknown[] }>(
    '/v1/tools/catalog',
    { method: 'GET' },
    fetchImpl,
  );
  const sources = Array.isArray(data.sources) ? data.sources : [];
  const slash = Array.isArray(data.slash_commands) ? data.slash_commands : [];
  const out: ToolCatalogEntry[] = [];
  for (const raw of sources) {
    const r = rec(raw);
    const path = str(r.path);
    if (!path) continue;
    out.push({
      name: str(r.label) || path,
      source: path,
      description: path,
      category: 'Tool source',
      kind: 'source',
    });
  }
  for (const raw of slash) {
    const r = rec(raw);
    const name = str(r.name);
    if (!name) continue;
    out.push({
      name: '/' + name.replace(/^\//, ''),
      description: str(r.description) || str(r.usage) || undefined,
      category: str(r.category) || 'Slash command',
      source: str(r.surface) || undefined,
      kind: 'slash_command',
    });
  }
  return out;
}

export async function listActiveTools(fetchImpl?: typeof fetch): Promise<ToolCatalogEntry[]> {
  const data = await cfgReq<{ tools?: ToolCatalogEntry[] }>('/v1/tools', { method: 'GET' }, fetchImpl);
  return Array.isArray(data.tools) ? data.tools.map((t) => ({ ...t, kind: t.kind ?? 'tool' })) : [];
}

export async function listSkillsCatalog(fetchImpl?: typeof fetch): Promise<SkillCatalogEntry[]> {
  const data = await cfgReq<{ skills?: SkillCatalogEntry[] }>('/v1/skills', { method: 'GET' }, fetchImpl);
  return Array.isArray(data.skills) ? data.skills : [];
}

export async function listSkillImporters(fetchImpl?: typeof fetch): Promise<SkillImporterEntry[]> {
  const data = await cfgReq<{ sources?: unknown[]; importers?: unknown[] }>(
    '/v1/skills/importers',
    { method: 'GET' },
    fetchImpl,
  );
  const raw = Array.isArray(data.sources) ? data.sources : Array.isArray(data.importers) ? data.importers : [];
  const out: SkillImporterEntry[] = [];
  for (const item of raw) {
    if (typeof item === 'string') {
      out.push({ id: item, source: item, label: item });
      continue;
    }
    const r = rec(item);
    const source = str(r.source) || str(r.id);
    if (!source) continue;
    const count = typeof r.skill_count === 'number' ? r.skill_count : undefined;
    const path = str(r.path) || undefined;
    out.push({
      id: source,
      source,
      label: str(r.label) || source,
      path,
      docs: Array.isArray(r.docs) ? r.docs.map(String) : undefined,
      skill_count: count,
      description:
        str(r.description) ||
        [path, typeof count === 'number' ? count + ' skill' + (count === 1 ? '' : 's') : ''].filter(Boolean).join(' · ') ||
        undefined,
      available: typeof r.available === 'boolean' ? r.available : true,
    });
  }
  return out;
}

export async function runSkillImporter(
  source: string,
  opts?: { dryRun?: boolean; fetchImpl?: typeof fetch },
): Promise<Record<string, unknown>> {
  return cfgReq<Record<string, unknown>>(
    '/v1/skills/import',
    { method: 'POST', body: JSON.stringify({ source, dry_run: opts?.dryRun ?? false }) },
    opts?.fetchImpl,
  );
}

export function parseExecutionModes(modes: unknown) {
  return Array.isArray(modes)
    ? modes.map((m) => {
        const r = rec(m);
        return {
          id: str(r.id),
          label: str(r.label) || str(r.id),
          description: str(r.description),
          disabled: typeof r.disabled === 'boolean' ? r.disabled : undefined,
        };
      }).filter((m) => m.id)
    : undefined;
}

function toExecutionMode(data: Record<string, unknown>, fallback = ''): ExecutionModeConfig {
  const mode = str(data.autonomy_mode) || str(data.mode) || str(data.execution_mode) || fallback;
  const options = parseExecutionModes(data.modes);
  return {
    mode,
    autonomy_mode: mode,
    elevated: typeof data.elevated === 'boolean' ? data.elevated : undefined,
    options,
  };
}

export async function getExecutionMode(fetchImpl?: typeof fetch): Promise<ExecutionModeConfig> {
  const data = await cfgReq<Record<string, unknown>>('/v1/execution-mode', { method: 'GET' }, fetchImpl);
  return toExecutionMode(data);
}

export async function setExecutionMode(
  autonomyMode: AutonomyMode | string,
  fetchImpl?: typeof fetch,
): Promise<ExecutionModeConfig> {
  const data = await cfgReq<Record<string, unknown>>(
    '/v1/execution-mode',
    { method: 'PUT', body: JSON.stringify({ autonomy_mode: autonomyMode }) },
    fetchImpl,
  );
  return toExecutionMode(data, autonomyMode);
}

function toAuthorized(data: Record<string, unknown>): AuthorizedSettingsConfig {
  const s = rec(data.settings ?? data);
  if (typeof s.direct_chat !== 'boolean' || typeof s.owner_autonomy !== 'boolean') {
    throw new Error('Gateway did not return both authorized run settings.');
  }
  return { direct_chat: s.direct_chat, owner_autonomy: s.owner_autonomy };
}

export async function getAuthorizedSettings(fetchImpl?: typeof fetch): Promise<AuthorizedSettingsConfig> {
  const data = await cfgReq<Record<string, unknown>>('/v1/authorized/settings', { method: 'GET' }, fetchImpl);
  return toAuthorized(data);
}

export async function updateAuthorizedSettings(
  patch: Partial<AuthorizedSettingsConfig>,
  fetchImpl?: typeof fetch,
): Promise<AuthorizedSettingsConfig> {
  const body: Partial<AuthorizedSettingsConfig> = {};
  if (typeof patch.direct_chat === 'boolean') body.direct_chat = patch.direct_chat;
  if (typeof patch.owner_autonomy === 'boolean') body.owner_autonomy = patch.owner_autonomy;
  const data = await cfgReq<Record<string, unknown>>(
    '/v1/authorized/settings',
    { method: 'PUT', body: JSON.stringify(body) },
    fetchImpl,
  );
  const saved = toAuthorized(data);
  for (const key of ['direct_chat', 'owner_autonomy'] as const) {
    if (body[key] !== undefined && saved[key] !== body[key]) {
      throw new Error('Gateway did not confirm the requested authorized run setting.');
    }
  }
  return saved;
}
