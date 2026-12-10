/** Ref-counted shared EventSource for Studio's `/events` stream.
 *
 * Chrome enforces a 6-connection HTTP/1.1 limit per origin. Keeping a single
 * `/events` stream shared by App, GatewayBrowser, notifications, and RichTUI
 * (and closing it immediately on `pagehide`) prevents SSE sockets from starving
 * `/api/*` fetches, iframe loads, and route navigations.
 */

import { isStudioCanonicalWsEnabled } from "./canonical/wsTransportFlag";

type Listener = (event: MessageEvent) => void;

const listeners = new Set<Listener>();
let source: EventSource | null = null;
let unloadWired = false;

function teardown() {
  if (source) {
    try {
      source.close();
    } catch {
      // ignore
    }
    source = null;
  }
}

function connect() {
  if (source || typeof EventSource === 'undefined' || listeners.size === 0) return;
  const es = new EventSource('/events');
  es.onmessage = (event) => {
    for (const fn of [...listeners]) {
      try {
        fn(event);
      } catch {
        // isolate subscriber failures
      }
    }
  };
  source = es;
}

function wireUnload() {
  if (unloadWired || typeof window === 'undefined') return;
  unloadWired = true;
  window.addEventListener('pagehide', teardown);
  window.addEventListener('beforeunload', teardown);
  window.addEventListener('pageshow', (event) => {
    if (event.persisted && listeners.size > 0) {
      teardown();
      connect();
    }
  });
}

export function subscribeStudioEvents(listener: Listener): () => void {
  if (isStudioCanonicalWsEnabled()) {
    return () => {};
  }
  listeners.add(listener);
  if (!source && typeof EventSource !== 'undefined') {
    wireUnload();
    connect();
  }
  return () => {
    listeners.delete(listener);
    if (listeners.size === 0) {
      teardown();
    }
  };
}
