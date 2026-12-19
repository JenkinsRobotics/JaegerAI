/* Jaeger AI Web Push Service Worker (G13) */
self.addEventListener('push', (event) => {
  let payload = { title: 'Jaeger AI', body: 'New notification', url: '/' };
  try {
    if (event.data) {
      const parsed = event.data.json();
      if (parsed && typeof parsed === 'object') {
        payload = {
          title: typeof parsed.title === 'string' && parsed.title ? parsed.title : 'Jaeger AI',
          body: typeof parsed.body === 'string' ? parsed.body : '',
          url: typeof parsed.url === 'string' && parsed.url ? parsed.url : '/',
          tag: typeof parsed.tag === 'string' ? parsed.tag : undefined,
          data: parsed.data && typeof parsed.data === 'object' ? parsed.data : {},
        };
      }
    }
  } catch {
    try {
      const txt = event.data ? event.data.text() : '';
      if (txt) payload.body = txt;
    } catch {
      // keep default payload
    }
  }

  event.waitUntil(
    self.registration.showNotification(payload.title, {
      body: payload.body,
      tag: payload.tag,
      icon: '/jaeger-mark.svg',
      data: { url: payload.url, ...(payload.data || {}) },
    })
  );
});

self.addEventListener('notificationclick', (event) => {
  event.notification.close();
  const targetUrl =
    (event.notification && event.notification.data && typeof event.notification.data.url === 'string'
      ? event.notification.data.url
      : '/') || '/';

  event.waitUntil(
    self.clients.matchAll({ type: 'window', includeUncontrolled: true }).then((clients) => {
      for (const client of clients) {
        if ('focus' in client) {
          client.focus();
          if ('navigate' in client && targetUrl !== '/') {
            return client.navigate(targetUrl).catch(() => client);
          }
          return client;
        }
      }
      if (self.clients.openWindow) {
        return self.clients.openWindow(targetUrl);
      }
      return undefined;
    })
  );
});
