import type { SysMonPayload } from './agent.ts';

export async function systemMonitor(): Promise<SysMonPayload | null> {
  const response = await fetch('/v1/system/monitor', { cache: 'no-store' });
  return response.ok ? response.json() : null;
}

export async function relievePressure(): Promise<{ monitor?: SysMonPayload; actions?: string[] }> {
  const response = await fetch('/v1/system/monitor/relieve', {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}',
  });
  const result = await response.json().catch(() => null);
  if (!response.ok || !result || result.ok === false) throw new Error(result?.error || 'Relief failed');
  return result;
}
