// Applies the macOS scene budget (jaeger:scene-budget) to Nexus animation work.
// The native app writes document.documentElement.dataset.jaegerSceneBudget first
// ('active' | 'low-power' | 'hidden') and then dispatches a plain Event.
// This module mirrors that value onto the root element and gates requestAnimationFrame
// callbacks so hidden windows stop drawing and low-power windows draw at a reduced rate.

import { normalizeMacSceneBudget, readMacSceneBudget, type MacSceneBudget } from './macMenuBridge.ts';

export const SCENE_BUDGET_EVENT = 'jaeger:scene-budget-applied';
const LOW_POWER_MIN_GAP_MS = 1000 / 12;
const LOGICAL_ID_BASE = 1_000_000_000;

type RafHost = {
  requestAnimationFrame: (cb: FrameRequestCallback) => number;
  cancelAnimationFrame: (id: number) => void;
};

export function applyMacSceneBudget(
  budget: MacSceneBudget,
  doc: Document | undefined = typeof document !== 'undefined' ? document : undefined,
): MacSceneBudget {
  const normalized = normalizeMacSceneBudget(budget);
  if (doc?.documentElement) {
    doc.documentElement.dataset.jaegerSceneBudget = normalized;
    doc.documentElement.classList.toggle('jaeger-scene-low-power', normalized === 'low-power');
    doc.documentElement.classList.toggle('jaeger-scene-hidden', normalized === 'hidden');
  }
  if (typeof window !== 'undefined') {
    window.dispatchEvent(new CustomEvent(SCENE_BUDGET_EVENT, { detail: { budget: normalized } }));
  }
  return normalized;
}

export function installSceneBudgetScheduler(
  host: RafHost | undefined = typeof window !== 'undefined' ? window : undefined,
  readBudget: () => MacSceneBudget = () => readMacSceneBudget(),
  now: () => number = () => (typeof performance !== 'undefined' ? performance.now() : Date.now()),
): () => void {
  if (!host) return () => {};
  const nativeRaf = host.requestAnimationFrame.bind(host);
  const nativeCancel = host.cancelAnimationFrame.bind(host);
  const pending = new Map<number, number>();
  const lastRun = new WeakMap<FrameRequestCallback, number>();
  let nextLogical = LOGICAL_ID_BASE;

  const schedule = (logical: number, cb: FrameRequestCallback): void => {
    const nativeId = nativeRaf((time) => {
      if (!pending.has(logical)) return;
      const budget = readBudget();
      if (budget === 'hidden') {
        schedule(logical, cb);
        return;
      }
      if (budget === 'low-power') {
        const previous = lastRun.get(cb);
        const clock = now();
        if (previous !== undefined && clock - previous < LOW_POWER_MIN_GAP_MS) {
          schedule(logical, cb);
          return;
        }
        lastRun.set(cb, clock);
      }
      pending.delete(logical);
      cb(time);
    });
    pending.set(logical, nativeId);
  };

  host.requestAnimationFrame = (cb) => {
    const logical = nextLogical++;
    schedule(logical, cb);
    return logical;
  };
  host.cancelAnimationFrame = (id) => {
    const nativeId = pending.get(id);
    if (nativeId !== undefined) {
      pending.delete(id);
      nativeCancel(nativeId);
      return;
    }
    nativeCancel(id);
  };

  return () => {
    host.requestAnimationFrame = nativeRaf;
    host.cancelAnimationFrame = nativeCancel;
    pending.clear();
  };
}
