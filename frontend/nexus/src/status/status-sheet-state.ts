// Pure open/close state for the Jaeger Status sheet (BUG-020 / D-1).
// main.tsx feeds jaeger:open-status details through this reducer and renders <StatusSheet>.

import type { StatusSheetSection } from './StatusSheet.tsx';

export type StatusSheetView = {
  open: boolean;
  section: StatusSheetSection;
};

export const CLOSED_STATUS_SHEET: StatusSheetView = { open: false, section: 'overview' };

export function statusSheetSectionOf(value: unknown): StatusSheetSection {
  return value === 'machines' || value === 'modules' || value === 'overview' ? value : 'overview';
}

export function openStatusSheetView(detail?: { section?: unknown } | null): StatusSheetView {
  return { open: true, section: statusSheetSectionOf(detail?.section) };
}

export function closeStatusSheetView(state: StatusSheetView): StatusSheetView {
  return { ...state, open: false };
}
