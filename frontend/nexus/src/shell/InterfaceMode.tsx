import { createContext, useContext } from 'react';
import type { WorkbenchMode } from '../workbench/model.ts';

export const InterfaceMode = createContext<{
  mode: WorkbenchMode;
  change: (mode: WorkbenchMode) => void;
} | null>(null);

export function ModePicker() {
  const control = useContext(InterfaceMode);
  if (!control) return null;
  return <div className="jg-mode-picker" role="group" aria-label="Interface mode">
    {(['simple','advanced'] as const).map(mode =>
      <button type="button" key={mode} aria-pressed={control.mode === mode}
        onClick={() => control.change(mode)}>{mode === 'simple' ? 'Simple' : 'Advanced'}</button>
    )}
  </div>;
}
