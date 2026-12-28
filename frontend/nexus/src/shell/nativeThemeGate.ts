// Decide whether Nexus may tell the Mac shell its theme (BUG-019 / D-3).
// Before the saved appearance loads, dataset.nexusTheme is unset and the page
// defaults to dark. Posting that default would flash dark chrome for light/system users.

import type { NativeTheme } from './macMenuBridge.ts';

export function nativeThemeToNotify(input: {
  queryTheme?: string | null;
  savedTheme?: string | null;
  appearanceSettled?: boolean;
}): NativeTheme | null {
  if (input.queryTheme === 'light' || input.queryTheme === 'dark') return input.queryTheme;
  if (input.savedTheme === 'light' || input.savedTheme === 'dark' || input.savedTheme === 'system') {
    return input.savedTheme;
  }
  if (input.appearanceSettled) return 'dark';
  return null;
}
