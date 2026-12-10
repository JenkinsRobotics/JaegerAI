/*
 * Jaeger Studio service worker — safe static shell + offline fallback + Web Push.
 *
 * Strictly NEVER caches:
 *   - SSE streams (/v1/sessions/*/events, /events, Accept: text/event-stream)
 *   - WebSockets (/v1/ws, upgrade: websocket)
 *   - Mutating requests (non-GET) or API routes (/v1/*, /api/*, /agent/*, /ui/config, /health)
 */
const CACHE_NAME = 'jaeger-studio-shell-v2';
const PRECACHE_URLS = [
  '/',
  '/manifest.webmanifest',
  '/identity/shield-app.png',
  '/identity/legacy-app.png',
];

const OFFLINE_HTML = `<!doctype html>
<html lang="en" data-theme="dark">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0, viewport-fit=cover">
<meta name="theme-color" content="#0b0e14">
<title>Jaeger — Offline</title>
<style>
  html, body { margin: 0; height: 100%; background: #0b0e14; color: #e6edf7; font: 15px/1.5 -apple-system, BlinkMacSystemFont, sans-serif; display: grid; place-items: center; }
  main { max-width: 380px; padding: 24px; border: 1px solid rgba(255,255,255,0.12); border-radius: 16px; background: #141923; text-align: center; }
  h1 { margin: 0 0 8px; font-size: 18px; }
  p { margin: 0 0 16px; color: #9aa7bc; font-size: 14px; }
  button { appearance: none; border: 1px solid rgba(255,255,255,0.2); background: #1f2735; color: #fff; border-radius: 10px; padding: 10px 18px; font: inherit; cursor: pointer; }
</style>
</head>
<body>
  <main>
    <h1>Jaeger is offline</h1>
    <p>Waiting for your Gateway or network connection to return.</p>
    <button type="button" onclick="location.reload()">Retry</button>
  </main>
</body>
</html>`;

const NEVER_CACHE_PREFIXES = [
  '/v1/',
  '/api/',
  '/agent/',
  '/events',
  '/ui/config',
  '/health',
  '/say',
  '/interrupt',
  '/avatar/',
  '/settings/',
  '/hardware/',
  '/perform/',
  '/texts/',
  '/system/',
  '/experience/',
  '/workspace-api/',
  '/assets/file',
];

function isBypassedRequest(request, url) {
  if (request.method !== 'GET') return true;
  if (url.origin !== self.location.origin) return true;
  const accept = (request.headers.get('accept') || '').toLowerCase();
  if (accept.includes('text/event-stream')) return true;
  const upgrade = (request.headers.get('upgrade') || '').toLowerCase();
  if (upgrade === 'websocket') return true;
  if (/^\/v1\/sessions\/[^/]+\/events/.test(url.pathname)) return true;
  return NEVER_CACHE_PREFIXES.some((prefix) => url.pathname === prefix || url.pathname.startsWith(prefix));
}

function isStaticAsset(url, request) {
  if (['script', 'style', 'image', 'font', 'manifest'].includes(request.destination)) return true;
  return url.pathname.startsWith('/assets/') || url.pathname.startsWith('/identity/') || url.pathname.endsWith('.webmanifest');
}

self.addEventListener('install', (event) => {
  event.waitUntil((async () => {
    try {
      const cache = await caches.open(CACHE_NAME);
      await Promise.all(PRECACHE_URLS.map((item) => cache.add(item).catch(() => undefined)));
    } catch (_) {}
    await self.skipWaiting();
  })());
});

self.addEventListener('activate', (event) => {
  event.waitUntil((async () => {
    try {
      const keys = await caches.keys();
      await Promise.all(keys.filter((k) => k !== CACHE_NAME).map((k) => caches.delete(k)));
    } catch (_) {}
    await self.clients.claim();
  })());
});

self.addEventListener('fetch', (event) => {
  const { request } = event;
  const url = new URL(request.url);
  if (isBypassedRequest(request, url)) return;

  if (request.mode === 'navigate') {
    event.respondWith((async () => {
      try {
        const networkResponse = await fetch(request);
        if (networkResponse && networkResponse.ok && networkResponse.type === 'basic') {
          const cache = await caches.open(CACHE_NAME);
          cache.put('/', networkResponse.clone()).catch(() => undefined);
        }
        return networkResponse;
      } catch (_) {
        const cached = await caches.match('/') || await caches.match(request);
        return cached || new Response(OFFLINE_HTML, {
          status: 503,
          headers: { 'Content-Type': 'text/html; charset=utf-8', 'Cache-Control': 'no-store' },
        });
      }
    })());
    return;
  }

  if (isStaticAsset(url, request)) {
    event.respondWith((async () => {
      const cache = await caches.open(CACHE_NAME);
      const cached = await cache.match(request);
      const networkPromise = fetch(request).then((response) => {
        if (response && response.ok && response.type === 'basic') {
          cache.put(request, response.clone()).catch(() => undefined);
        }
        return response;
      }).catch(() => undefined);
      if (cached) {
        event.waitUntil(networkPromise);
        return cached;
      }
      const fresh = await networkPromise;
      return fresh || new Response('', { status: 504 });
    })());
  }
});

function readPayload(event) {
  if (!event.data) return {};
  try { return event.data.json() || {}; } catch (_) {
    try { return { body: event.data.text() }; } catch (_) { return {}; }
  }
}

self.addEventListener('push', (event) => {
  const data = readPayload(event);
  const title = data.title || 'Jaeger';
  const options = {
    body: data.body || '',
    icon: '/identity/shield-app.png',
    badge: '/identity/shield-app.png',
    tag: data.tag || data.type || 'jaeger',
    renotify: !data.silent,
    silent: !!data.silent,
    timestamp: Date.now(),
    data: { url: data.url || '/', type: data.type || '' },
  };
  event.waitUntil((async () => {
    try {
      if (typeof data.badge === 'number' && self.navigator && 'setAppBadge' in self.navigator) {
        if (data.badge > 0) await self.navigator.setAppBadge(data.badge);
        else await self.navigator.clearAppBadge();
      }
    } catch (_) {}
    await self.registration.showNotification(title, options);
    const wins = await self.clients.matchAll({ type: 'window', includeUncontrolled: true });
    wins.forEach((c) => c.postMessage({ type: 'jaeger:push', payload: data }));
  })());
});

self.addEventListener('notificationclick', (event) => {
  event.notification.close();
  const url = new URL((event.notification.data && event.notification.data.url) || '/', self.location.origin).href;
  event.waitUntil((async () => {
    const wins = await self.clients.matchAll({ type: 'window', includeUncontrolled: true });
    const win = wins.find((c) => c.url.startsWith(self.location.origin));
    if (win) {
      try { await win.focus(); } catch (_) {}
      win.postMessage({ type: 'jaeger:push-open', url });
      return;
    }
    await self.clients.openWindow(url);
  })());
});

self.addEventListener('pushsubscriptionchange', (event) => {
  event.waitUntil((async () => {
    const wins = await self.clients.matchAll({ type: 'window', includeUncontrolled: true });
    wins.forEach((c) => c.postMessage({ type: 'jaeger:push-resubscribe' }));
  })());
});
