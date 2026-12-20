import type {
  MemoryRecord,
  MemoryRecordKind,
  MemoryRecordScope,
  MemoryRecordUpdateInput,
  ProjectMemoryScopeMode,
} from '../gateway/types.ts';

export const MEMORY_KIND_OPTIONS: ReadonlyArray<{ value: MemoryRecordKind; label: string }> = [
  { value: 'fact', label: 'Fact' },
  { value: 'user', label: 'User profile' },
  { value: 'learning', label: 'Learning' },
  { value: 'wiki', label: 'Wiki' },
];

export const MEMORY_SCOPE_OPTIONS: ReadonlyArray<{ value: MemoryRecordScope; label: string }> = [
  { value: 'global', label: 'Global' },
  { value: 'project', label: 'Project' },
];

export const PROJECT_MEMORY_MODE_OPTIONS: ReadonlyArray<{
  value: ProjectMemoryScopeMode;
  label: string;
  description: string;
}> = [
  {
    value: 'default',
    label: 'Default (global + project)',
    description: 'Uses both global memory and memories scoped to this project.',
  },
  {
    value: 'project_only',
    label: 'Project only',
    description: 'Restricts recall to memories scoped specifically to this project.',
  },
  {
    value: 'off',
    label: 'Off (disabled)',
    description: 'Disables memory recall for this project.',
  },
];

export function kindLabel(kind: MemoryRecordKind): string {
  switch (kind) {
    case 'user':
      return 'User profile';
    case 'learning':
      return 'Learning';
    case 'wiki':
      return 'Wiki';
    case 'fact':
    default:
      return 'Fact';
  }
}

export function scopeLabel(scope: MemoryRecordScope, projectId: string | null): string {
  if (scope === 'project') {
    return projectId ? 'Project: ' + projectId : 'Project';
  }
  return 'Global';
}

export function projectModeLabel(mode: ProjectMemoryScopeMode): string {
  const found = PROJECT_MEMORY_MODE_OPTIONS.find((opt) => opt.value === mode);
  return found ? found.label : mode;
}

export function projectModeDescription(mode: ProjectMemoryScopeMode): string {
  const found = PROJECT_MEMORY_MODE_OPTIONS.find((opt) => opt.value === mode);
  return found ? found.description : '';
}

export interface MemoryCountsSummary {
  total: number;
  byKind: Record<MemoryRecordKind, number>;
  byScope: Record<MemoryRecordScope, number>;
}

export function summarizeMemoryCounts(records: readonly MemoryRecord[]): MemoryCountsSummary {
  const byKind: Record<MemoryRecordKind, number> = { fact: 0, learning: 0, user: 0, wiki: 0 };
  const byScope: Record<MemoryRecordScope, number> = { global: 0, project: 0 };
  for (const rec of records) {
    if (Object.hasOwn(byKind, rec.kind)) byKind[rec.kind] += 1;
    if (Object.hasOwn(byScope, rec.scope)) byScope[rec.scope] += 1;
  }
  return { total: records.length, byKind, byScope };
}

export function formatMemoryTimestamp(epochSec: number | null | undefined): string {
  if (typeof epochSec !== 'number' || !Number.isFinite(epochSec) || epochSec <= 0) return '—';
  try {
    return new Date(epochSec * 1000).toLocaleString();
  } catch {
    return String(epochSec);
  }
}

export interface MemoryEditDraft {
  text: string;
  scope: MemoryRecordScope;
  project_id: string;
  reason: string;
}

/**
 * Compute a minimal PATCH payload for /v1/memory/records/{id}, returning null
 * when no fields changed so the UI does not issue a 400 empty PATCH.
 */
export function buildMemoryUpdatePatch(
  original: MemoryRecord,
  draft: MemoryEditDraft,
): MemoryRecordUpdateInput | null {
  const patch: MemoryRecordUpdateInput = {};
  let changed = false;

  if (draft.text !== original.text) {
    patch.text = draft.text;
    changed = true;
  }

  const normalizedDraftProject = draft.scope === 'project' ? draft.project_id.trim() : '';
  const normalizedOrigProject = (original.project_id ?? '').trim();

  if (draft.scope !== original.scope) {
    patch.scope = draft.scope;
    changed = true;
  }
  if (normalizedDraftProject !== normalizedOrigProject) {
    patch.project_id = normalizedDraftProject || null;
    changed = true;
  }

  const draftReason = draft.reason.trim();
  const origReason = (original.reason ?? '').trim();
  if (draftReason !== origReason) {
    patch.reason = draftReason;
    changed = true;
  }

  return changed ? patch : null;
}

export function extractDistinctProjectIds(records: readonly MemoryRecord[]): string[] {
  const seen = new Set<string>();
  for (const rec of records) {
    if (rec.project_id && rec.project_id.trim()) {
      seen.add(rec.project_id.trim());
    }
  }
  return Array.from(seen).sort((a, b) => a.localeCompare(b));
}
