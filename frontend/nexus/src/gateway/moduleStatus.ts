// Typed API adapter for GET /v1/system/module-status (jaeger-status 40-module health & maturity).

export type ModuleHealthState =
  | 'healthy'
  | 'degraded'
  | 'failing'
  | 'stale'
  | 'unknown'
  | 'disabled'
  | 'not_installed'
  | string;

export type ModuleMaturityLevel =
  | 'missing'
  | 'designed'
  | 'implemented'
  | 'unit_tested'
  | 'integration_tested'
  | 'live_verified'
  | 'sustained_proven'
  | string;

export interface ModuleStatusRecord {
  module: string;
  maturity: ModuleMaturityLevel;
  health: ModuleHealthState;
  category?: string;
  package_hash?: string;
  evidence_ids: string[];
  reasons: string[];
  degraded_by: string[];
  last_evidence_at: number | null;
  computed_at: number;
}

export interface ModuleStatusSummary {
  healthy: number;
  degraded: number;
  failing: number;
  stale: number;
  disabled: number;
  not_installed: number;
  unknown: number;
}

export interface ModuleStatusResponse {
  ok: boolean;
  enabled: boolean;
  flag: string;
  total_modules: number;
  summary: ModuleStatusSummary;
  modules: ModuleStatusRecord[];
  reason?: string;
}

export async function fetchModuleStatus(
  opts?: { module?: string; signal?: AbortSignal; fetchImpl?: typeof fetch },
): Promise<ModuleStatusResponse> {
  const fn = opts?.fetchImpl ?? fetch;
  const qs = opts?.module ? '?module=' + encodeURIComponent(opts.module) : '';
  const response = await fn('/v1/system/module-status' + qs, {
    method: 'GET',
    cache: 'no-store',
    signal: opts?.signal,
  });
  const body = (await response.json().catch(() => ({}))) as Record<string, unknown>;
  if (!response.ok || body.ok !== true) {
    throw new Error(typeof body.error === 'string' ? body.error : 'Module status unavailable');
  }
  const summaryRaw = (body.summary && typeof body.summary === 'object' ? body.summary : {}) as Record<string, unknown>;
  const modulesRaw = Array.isArray(body.modules) ? body.modules : [];
  return {
    ok: true,
    enabled: Boolean(body.enabled),
    flag: typeof body.flag === 'string' ? body.flag : 'JAEGER_MODULE_STATUS_ENABLED',
    total_modules: typeof body.total_modules === 'number' ? body.total_modules : modulesRaw.length,
    summary: {
      healthy: Number(summaryRaw.healthy ?? 0),
      degraded: Number(summaryRaw.degraded ?? 0),
      failing: Number(summaryRaw.failing ?? 0),
      stale: Number(summaryRaw.stale ?? 0),
      disabled: Number(summaryRaw.disabled ?? 0),
      not_installed: Number(summaryRaw.not_installed ?? 0),
      unknown: Number(summaryRaw.unknown ?? 0),
    },
    modules: modulesRaw.map((m: Record<string, unknown>) => ({
      module: String(m.module ?? ''),
      maturity: String(m.maturity ?? 'missing'),
      health: String(m.health ?? 'unknown'),
      category: typeof m.category === 'string' ? m.category : undefined,
      package_hash: typeof m.package_hash === 'string' ? m.package_hash : undefined,
      evidence_ids: Array.isArray(m.evidence_ids) ? m.evidence_ids.map(String) : [],
      reasons: Array.isArray(m.reasons) ? m.reasons.map(String) : [],
      degraded_by: Array.isArray(m.degraded_by) ? m.degraded_by.map(String) : [],
      last_evidence_at: typeof m.last_evidence_at === 'number' ? m.last_evidence_at : null,
      computed_at: typeof m.computed_at === 'number' ? m.computed_at : 0,
    })),
    reason: typeof body.reason === 'string' ? body.reason : undefined,
  };
}
