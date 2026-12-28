// Global custom event hook for opening the compact Jaeger Status sheet from any surface
// (desktop status bar chip, Home status line, Settings, or Lane 1 Chat machine-status badge).

export const JAEGER_OPEN_STATUS_EVENT = 'jaeger:open-status';

export interface OpenStatusDetail {
  section?: 'overview' | 'machines' | 'modules';
}

export function openStatusSheet(detail?: OpenStatusDetail): void {
  if (typeof window === 'undefined') return;
  window.dispatchEvent(new CustomEvent<OpenStatusDetail>(JAEGER_OPEN_STATUS_EVENT, { detail }));
}

export function onOpenStatusSheet(handler: (detail?: OpenStatusDetail) => void): () => void {
  if (typeof window === 'undefined') return () => {};
  const listener = (ev: Event) => {
    const custom = ev as CustomEvent<OpenStatusDetail | undefined>;
    handler(custom.detail);
  };
  window.addEventListener(JAEGER_OPEN_STATUS_EVENT, listener);
  return () => window.removeEventListener(JAEGER_OPEN_STATUS_EVENT, listener);
}
