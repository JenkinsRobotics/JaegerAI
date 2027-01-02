import type { Studio, Job } from '../gateway/studios.ts';
import type { WorkItem } from '../work/workNavigation.ts';
export type StudioItem = Extract<WorkItem, { kind: 'studio' }>;
export function studioItem(spec: Studio, project = '', label = spec.title): StudioItem {
  return { kind: 'studio', id: spec.id, label, project };
}
export function latestProjects(jobs: Job[]) {
  const seen = new Set<string>();
  return jobs.filter((j) => !seen.has(j.project) && seen.add(j.project));
}
export const running = (job: Job) => job.status === 'running' || job.status === 'stopping';
export function readInputs(spec: Studio, values: Record<string, string>) {
  const args: Record<string, unknown> = {};
  for (const f of spec.fields) {
    const v = values[f.name];
    if (typeof v !== 'string' || !v.trim()) continue;
    if (f.kind === 'array') {
      try {
        args[f.name] = JSON.parse(v);
        if (!Array.isArray(args[f.name])) throw Error();
      } catch {
        throw Error('Enter a JSON list for ' + f.label + '.');
      }
    } else args[f.name] = f.kind === 'string' ? v : f.kind === 'boolean' ? v === 'true' : Number(v);
  }
  return args;
}
export function inputValues(job?: Job) {
  return Object.fromEntries(
    Object.entries(job?.inputs ?? {}).map(([k, v]) => [
      k,
      typeof v === 'string' ? v : JSON.stringify(v, null, 2),
    ]),
  );
}
