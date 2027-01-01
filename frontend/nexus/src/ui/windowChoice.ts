import { useCallback, useState } from 'react';

// Store only stable view identifiers. Each browser window keeps its own selection.
export function useWindowChoice<T extends string>(key: string, choices: readonly T[], fallback: T) {
  const storageKey = 'jaeger.view.' + key;
  const [value, setValue] = useState<T>(() => {
    try {
      const saved = window.sessionStorage.getItem(storageKey);
      return choices.find(choice => choice === saved) ?? fallback;
    } catch { return fallback; }
  });
  const choose = useCallback((next: T) => {
    setValue(next);
    try { window.sessionStorage.setItem(storageKey, next); } catch { /* Keep in memory. */ }
  }, [storageKey]);
  return [value, choose] as const;
}
