// Pure formatting and file-extraction helpers for ToolCard drawers.
export function hasDisplayArgs(args: unknown): boolean {
  if (args === undefined || args === null || args === '') return false;
  if (typeof args === 'object' && !Array.isArray(args)) {
    return Object.keys(args as Record<string, unknown>).length > 0;
  }
  return true;
}

export function formatToolDuration(durationMs?: number): string {
  if (typeof durationMs !== 'number' || !Number.isFinite(durationMs) || durationMs < 0) return '';
  if (durationMs < 1000) return `${Math.round(durationMs)}ms`;
  return `${(durationMs / 1000).toFixed(durationMs < 10000 ? 2 : 1)}s`;
}

export function formatToolArgs(args: unknown, argsDelta?: string): string {
  if (hasDisplayArgs(args)) {
    if (typeof args === 'string') return args;
    try {
      return JSON.stringify(args, null, 2);
    } catch {
      return String(args);
    }
  }
  return argsDelta?.trim() ? argsDelta : '';
}

export function extractToolFiles(args: unknown): string[] {
  if (!args || typeof args !== 'object' || Array.isArray(args)) return [];
  const rec = args as Record<string, unknown>;
  const found: string[] = [];
  const push = (val: unknown) => {
    if (typeof val === 'string' && val.trim() && !found.includes(val.trim())) {
      found.push(val.trim());
    }
  };
  for (const key of ['path', 'file_path', 'target_file', 'filename', 'file', 'src', 'dest']) {
    push(rec[key]);
  }
  for (const key of ['paths', 'files', 'changed_files']) {
    const arr = rec[key];
    if (Array.isArray(arr)) arr.forEach(push);
  }
  return found;
}
