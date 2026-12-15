// The pure parts of the message bar's effort control: the gateway's reasoning_effort value ('low' | 'medium' | 'high')
// as the three choices Hermes shows (Low / Med / High), and which value the button shows while a choice is being saved.
// Kept in a .ts file (not the component) so the test runner can import it without a DOM or JSX.

export type Effort = 'low' | 'medium' | 'high';
export type EffortLabel = 'Low' | 'Med' | 'High';

export const EFFORTS: readonly Effort[] = ['low', 'medium', 'high'];
export const DEFAULT_EFFORT: Effort = 'medium';
export const EFFORT_FAILED_TITLE = 'Could not change effort';
export const EFFORT_TITLE = 'Reasoning effort';

/** Read the gateway's value. Anything missing or unknown is the default ("medium"), as Hermes does. */
export function effortFromValue(value: unknown): Effort {
  if (typeof value !== 'string') return DEFAULT_EFFORT;
  const v = value.trim().toLowerCase();
  if (v === 'low') return 'low';
  if (v === 'medium' || v === 'med') return 'medium';
  if (v === 'high') return 'high';
  return DEFAULT_EFFORT;
}

/** The short word on the button and in the menu. */
export function effortLabel(effort: Effort): EffortLabel {
  return effort === 'low' ? 'Low' : effort === 'high' ? 'High' : 'Med';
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
