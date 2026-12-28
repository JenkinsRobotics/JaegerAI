// Typed API adapter for Settings agent-config surfaces: tools, skills, execution mode, and authorized settings.

export interface ToolCatalogEntry {
  name: string;
  description?: string;
  category?: string;
  source?: string;
  read_only?: boolean;
  enabled?: boolean;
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
  id: string;
  label?: string;
  description?: string;
  available?: boolean;
}

export interface ExecutionModeConfig {
  mode: string;
  options?: Array<{ id: string; label?: string; description?: string } | string>;
}

export interface AuthorizedSettingsConfig {
  enabled?: boolean;
  default_ttl_seconds?: number;
  max_ttl_seconds?: number;
  [key: string]: unknown;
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

export async function listToolsCatalog(fetchImpl?: typeof fetch): Promise<ToolCatalogEntry[]> {
  const data = await cfgReq<{ tools?: ToolCatalogEntry[]; catalog?: ToolCatalogEntry[] }>(
    '/v1/tools/catalog',
    { method: 'GET' },
    fetchImpl,
  );
  const raw = Array.isArray(data.catalog) ? data.catalog : Array.isArray(data.tools) ? data.tools : [];
  return raw;
}

export async function listActiveTools(fetchImpl?: typeof fetch): Promise<ToolCatalogEntry[]> {
  const data = await cfgReq<{ tools?: ToolCatalogEntry[] }>('/v1/tools', { method: 'GET' }, fetchImpl);
  return Array.isArray(data.tools) ? data.tools : [];
}

export async function listSkillsCatalog(fetchImpl?: typeof fetch): Promise<SkillCatalogEntry[]> {
  const data = await cfgReq<{ skills?: SkillCatalogEntry[] }>('/v1/skills', { method: 'GET' }, fetchImpl);
  return Array.isArray(data.skills) ? data.skills : [];
}

export async function listSkillImporters(fetchImpl?: typeof fetch): Promise<SkillImporterEntry[]> {
  const data = await cfgReq<{ importers?: SkillImporterEntry[] }>(
    '/v1/skills/importers',
    { method: 'GET' },
    fetchImpl,
  );
  return Array.isArray(data.importers) ? data.importers : [];
}

export async function runSkillImporter(
  importerId: string,
  fetchImpl?: typeof fetch,
): Promise<Record<string, unknown>> {
  return cfgReq<Record<string, unknown>>(
    '/v1/skills/import',
    { method: 'POST', body: JSON.stringify({ importer: importerId }) },
    fetchImpl,
  );
}

export async function getExecutionMode(fetchImpl?: typeof fetch): Promise<ExecutionModeConfig> {
  const data = await cfgReq<{ mode?: string; execution_mode?: string; options?: ExecutionModeConfig['options'] }>(
    '/v1/execution-mode',
    { method: 'GET' },
    fetchImpl,
  );
  return {
    mode: data.mode ?? data.execution_mode ?? 'standard',
    options: data.options,
  };
}

export async function setExecutionMode(
  mode: string,
  fetchImpl?: typeof fetch,
): Promise<ExecutionModeConfig> {
  const data = await cfgReq<{ mode?: string; execution_mode?: string; options?: ExecutionModeConfig['options'] }>(
    '/v1/execution-mode',
    { method: 'PUT', body: JSON.stringify({ mode }) },
    fetchImpl,
  );
  return {
    mode: data.mode ?? data.execution_mode ?? mode,
    options: data.options,
  };
}

export async function getAuthorizedSettings(fetchImpl?: typeof fetch): Promise<AuthorizedSettingsConfig> {
  const data = await cfgReq<{ settings?: AuthorizedSettingsConfig }>('/v1/authorized/settings', { method: 'GET' }, fetchImpl);
  return data.settings ?? (data as unknown as AuthorizedSettingsConfig);
}

export async function updateAuthorizedSettings(
  patch: Partial<AuthorizedSettingsConfig>,
  fetchImpl?: typeof fetch,
): Promise<AuthorizedSettingsConfig> {
  const data = await cfgReq<{ settings?: AuthorizedSettingsConfig }>(
    '/v1/authorized/settings',
    { method: 'PUT', body: JSON.stringify(patch) },
    fetchImpl,
  );
  return data.settings ?? (data as unknown as AuthorizedSettingsConfig);
}
