// The pure parts of the message bar's effort control: the gateway's canonical reasoning_effort ladder
// ('none' | 'minimal' | 'low' | 'medium' | 'high' | 'xhigh' | 'max' | 'ultra') mapped to clean short labels
// matching Hermes / Jaeger Model Settings, and which value the button shows while a choice is being saved.
// Kept in a .ts file (not the component) so the test runner can import it without a DOM or JSX.

export type Effort = 'none' | 'minimal' | 'low' | 'medium' | 'high' | 'xhigh' | 'max' | 'ultra';
export type EffortLabel = 'Off' | 'Min' | 'Low' | 'Med' | 'High' | 'XHigh' | 'Max' | 'Ultra';

export const EFFORTS: readonly Effort[] = ['none', 'minimal', 'low', 'medium', 'high', 'xhigh', 'max', 'ultra'];
export const DEFAULT_EFFORT: Effort = 'medium';
export const EFFORT_FAILED_TITLE = 'Could not change effort';
export const EFFORT_TITLE = 'Reasoning effort';

const LABELS: Record<Effort, EffortLabel> = {
  none: 'Off',
  minimal: 'Min',
  low: 'Low',
  medium: 'Med',
  high: 'High',
  xhigh: 'XHigh',
  max: 'Max',
  ultra: 'Ultra',
};

/** Read the gateway's value. Anything missing or unknown is the default ("medium"), as Hermes does. */
export function effortFromValue(value: unknown): Effort {
  if (typeof value !== 'string') return DEFAULT_EFFORT;
  const v = value.trim().toLowerCase();
  if (v === 'none' || v === 'off' || v === 'disabled' || v === 'false' || v === '0') return 'none';
  if (v === 'minimal' || v === 'min') return 'minimal';
  if (v === 'low') return 'low';
  if (v === 'medium' || v === 'med') return 'medium';
  if (v === 'high') return 'high';
  if (v === 'xhigh' || v === 'x-high' || v === 'extra_high' || v === 'extra-high') return 'xhigh';
  if (v === 'max') return 'max';
  if (v === 'ultra') return 'ultra';
  return DEFAULT_EFFORT;
}

/** The short word on the button and in the menu. */
export function effortLabel(effort: Effort): EffortLabel {
  return LABELS[effort] ?? 'Med';
}

/** A choice in flight: which value was chosen and how the save stands. */
export type EffortSave = { chosen: Effort; state: 'saving' | 'saved' | 'failed' };

/**
 * The value the button shows. The old value stays on the button while the save runs and after a failure;
 * the chosen value appears only once the gateway took it.
 */
export function visibleEffort(saved: Effort, save: EffortSave | null): Effort {
  return save?.state === 'saved' ? save.chosen : saved;
}

/** The button's tooltip: the failure reason after a failed save, the purpose otherwise. */
export function effortTitle(save: EffortSave | null): string {
  return save?.state === 'failed' ? EFFORT_FAILED_TITLE : EFFORT_TITLE;
}

/** Whether a save is worth starting: choosing the value already in force does nothing. */
export function effortNeedsSave(saved: Effort, save: EffortSave | null, chosen: Effort): boolean {
  return chosen !== visibleEffort(saved, save) && save?.state !== 'saving';
}

export function effortLevels(model?: import('../gateway/types.ts').ModelInfo) {
  const levels = model?.capabilities?.reasoning_efforts;
  return model?.available === false ? [] : EFFORTS.filter(e => levels?.includes(e));
}

export function effectiveEffort(levels: readonly Effort[], value: unknown): Effort {
  const requested = effortFromValue(value);
  return levels.filter(e => EFFORTS.indexOf(e) <= EFFORTS.indexOf(requested)).at(-1) ?? levels[0] ?? DEFAULT_EFFORT;
}

export function fullEffortLabel(e: Effort) {
  return e === 'xhigh' ? 'Extra high' : e === 'medium' ? 'Medium' : e === 'minimal' ? 'Minimal' : effortLabel(e);
}
