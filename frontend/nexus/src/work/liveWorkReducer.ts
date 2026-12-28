// Pure state reducer & cursor/schema validation for jaeger.work.live.v1 snapshots and deltas.

import {
  LIVE_WORK_SCHEMA,
  type LiveWorkDelta,
  type LiveWorkSnapshot,
  type WorkModuleHealth,
  type WorkStep,
} from './liveWorkContract.ts';

export interface ReduceLiveWorkResult {
  snapshot: LiveWorkSnapshot;
  needsResync: boolean;
  reason?: string;
}

export interface SeqAdvanceResult {
  nextCursor: number;
  gap: boolean;
  duplicate: boolean;
}

export function isValidLiveWorkSchema(schema: unknown): boolean {
  return schema === LIVE_WORK_SCHEMA;
}

export function evaluateSeqAdvance(cursor: number, incomingSeq: number): SeqAdvanceResult {
  if (!Number.isFinite(incomingSeq) || incomingSeq <= 0) {
    return { nextCursor: cursor, gap: false, duplicate: false };
  }
  if (incomingSeq <= cursor) {
    return { nextCursor: cursor, gap: false, duplicate: true };
  }
  if (incomingSeq > cursor + 1) {
    return { nextCursor: incomingSeq, gap: true, duplicate: false };
  }
  return { nextCursor: incomingSeq, gap: false, duplicate: false };
}

export function recomputeHealthCounts(modules: readonly WorkModuleHealth[]): {
  up: number;
  degraded: number;
  down: number;
  off: number;
  unknown: number;
  open_defect_count: number;
} {
  let up = 0;
  let degraded = 0;
  let down = 0;
  let off = 0;
  let unknown = 0;
  let open_defect_count = 0;
  for (const mod of modules) {
    if (mod.health === 'up') up += 1;
    else if (mod.health === 'degraded') degraded += 1;
    else if (mod.health === 'down') down += 1;
    else if (mod.health === 'off') off += 1;
    else unknown += 1;
    open_defect_count += Array.isArray(mod.open_defects) ? mod.open_defects.length : 0;
  }
  return { up, degraded, down, off, unknown, open_defect_count };
}

function recomputePlanCounts(steps: readonly WorkStep[]): { done: number; verified: number; total: number } {
  let done = 0;
  let verified = 0;
  for (const step of steps) {
    const st = (step.state || '').trim().toLowerCase();
    if (st === 'done' || st === 'completed') done += 1;
    if (step.verification === 'verified') verified += 1;
  }
  return { done, verified, total: steps.length };
}

export function applyLiveWorkDelta(snapshot: LiveWorkSnapshot, delta: LiveWorkDelta): ReduceLiveWorkResult {
  if (!isValidLiveWorkSchema(snapshot.schema)) {
    return { snapshot, needsResync: true, reason: 'schema_mismatch' };
  }

  switch (delta.event) {
    case 'work.health.changed': {
      const idx = snapshot.health.modules.findIndex((m) => m.module === delta.module.module);
      const modules =
        idx >= 0
          ? snapshot.health.modules.map((m, i) => (i === idx ? delta.module : m))
          : [...snapshot.health.modules, delta.module];
      const counts = recomputeHealthCounts(modules);
      return {
        snapshot: {
          ...snapshot,
          health: {
            ...snapshot.health,
            enabled: true,
            ...counts,
            modules,
          },
        },
        needsResync: false,
      };
    }

    case 'work.run.started': {
      const idx = snapshot.runs.findIndex((r) => r.run_id === delta.run.run_id);
      const runs =
        idx >= 0
          ? snapshot.runs.map((r, i) => (i === idx ? delta.run : r))
          : [...snapshot.runs, delta.run];
      return { snapshot: { ...snapshot, runs }, needsResync: false };
    }

    case 'work.run.updated': {
      const idx = snapshot.runs.findIndex((r) => r.run_id === delta.run.run_id);
      if (idx < 0) {
        return { snapshot, needsResync: true, reason: 'unknown_run' };
      }
      const runs = snapshot.runs.map((r, i) => (i === idx ? delta.run : r));
      return { snapshot: { ...snapshot, runs }, needsResync: false };
    }

    case 'work.run.finished': {
      const runs = snapshot.runs.filter((r) => r.run_id !== delta.run_id);
      return { snapshot: { ...snapshot, runs }, needsResync: false };
    }

    case 'work.tool.started': {
      const idx = snapshot.runs.findIndex((r) => r.run_id === delta.run_id);
      if (idx < 0) {
        return { snapshot, needsResync: true, reason: 'unknown_run' };
      }
      const runs = snapshot.runs.map((r, i) =>
        i === idx ? { ...r, current_tool: delta.tool } : r,
      );
      return { snapshot: { ...snapshot, runs }, needsResync: false };
    }

    case 'work.tool.progress': {
      const idx = snapshot.runs.findIndex((r) => r.run_id === delta.run_id);
      if (idx < 0) {
        return { snapshot, needsResync: true, reason: 'unknown_run' };
      }
      const runs = snapshot.runs.map((r, i) => {
        if (i !== idx || !r.current_tool || r.current_tool.call_id !== delta.call_id) return r;
        return {
          ...r,
          current_tool: {
            ...r.current_tool,
            progress: delta.progress,
            fraction: delta.fraction,
          },
        };
      });
      return { snapshot: { ...snapshot, runs }, needsResync: false };
    }

    case 'work.tool.finished': {
      const idx = snapshot.runs.findIndex((r) => r.run_id === delta.run_id);
      if (idx < 0) {
        return { snapshot, needsResync: true, reason: 'unknown_run' };
      }
      const runs = snapshot.runs.map((r, i) => {
        if (i !== idx || !r.current_tool || r.current_tool.call_id !== delta.call_id) return r;
        return { ...r, current_tool: null };
      });
      return { snapshot: { ...snapshot, runs }, needsResync: false };
    }

    case 'work.step.changed': {
      const planIdx = snapshot.plans.findIndex((p) => p.plan_id === delta.step.plan_id);
      if (planIdx < 0) {
        return { snapshot, needsResync: true, reason: 'unknown_plan' };
      }
      const plan = snapshot.plans[planIdx];
      const stepIdx = plan.steps.findIndex((s) => s.step_id === delta.step.step_id);
      if (stepIdx < 0) {
        return { snapshot, needsResync: true, reason: 'unknown_step' };
      }
      const steps = plan.steps.map((s, i) => (i === stepIdx ? delta.step : s));
      const counts = recomputePlanCounts(steps);
      const plans = snapshot.plans.map((p, i) =>
        i === planIdx ? { ...p, steps, ...counts } : p,
      );
      return { snapshot: { ...snapshot, plans }, needsResync: false };
    }

    case 'work.plan.changed': {
      const planIdx = snapshot.plans.findIndex((p) => p.plan_id === delta.plan_id);
      if (planIdx < 0) {
        return { snapshot, needsResync: true, reason: 'unknown_plan' };
      }
      const plans = snapshot.plans.map((p, i) =>
        i === planIdx
          ? {
              ...p,
              state: delta.state,
              done: delta.done,
              verified: delta.verified,
              total: delta.total,
            }
          : p,
      );
      return { snapshot: { ...snapshot, plans }, needsResync: false };
    }

    case 'work.receipt.recorded': {
      const filtered = snapshot.receipts.filter((r) => r.receipt_id !== delta.receipt.receipt_id);
      const receipts = [delta.receipt, ...filtered].slice(0, 50);
      return { snapshot: { ...snapshot, receipts }, needsResync: false };
    }
  }
}
