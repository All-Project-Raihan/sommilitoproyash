/* সম্মিলিত প্রয়াস — service worker (v__ASSET_VERSION__)
 * Makes the site installable. Privacy first: HTML pages (which hold member/financial data)
 * are NEVER cached; only static assets (css/js/icons) are. Offline = friendly fallback page. */
const VERSION = '__ASSET_VERSION__';
const STATIC_CACHE = 'sp-static-' + VERSION;
const OFFLINE_URL = '/offline';
const PRECACHE = [
  OFFLINE_URL,
  '/static/logo.svg',
  '/static/icons/icon-192.png',
  '/static/icons/icon-512.png'
];

self.addEventListener('install', function (event) {
  event.waitUntil(
    caches.open(STATIC_CACHE).then(function (c) { return c.addAll(PRECACHE); }).then(function () { return self.skipWaiting(); })
  );
});

self.addEventListener('activate', function (event) {
  event.waitUntil(
    caches.keys().then(function (keys) {
      return Promise.all(keys.filter(function (k) { return k.indexOf('sp-static-') === 0 && k !== STATIC_CACHE; })
        .map(function (k) { return caches.delete(k); }));
    }).then(function () { return self.clients.claim(); })
  );
});

self.addEventListener('fetch', function (event) {
  var req = event.request;
  if (req.method !== 'GET') return;
  var url = new URL(req.url);
  if (url.origin !== self.location.origin) return;

  // Pages: always go to the network (fresh + private). Only when offline show the fallback page.
  if (req.mode === 'navigate') {
    event.respondWith(
      fetch(req).catch(function () { return caches.match(OFFLINE_URL); })
    );
    return;
  }

  // Static assets: serve from cache instantly, refresh in the background.
  if (url.pathname.indexOf('/static/') === 0) {
    event.respondWith(
      caches.open(STATIC_CACHE).then(function (cache) {
        return cache.match(req).then(function (hit) {
          var net = fetch(req).then(function (res) {
            if (res && res.ok) cache.put(req, res.clone());
            return res;
          }).catch(function () { return hit; });
          return hit || net;
        });
      })
    );
  }
  // Everything else (API calls, downloads, PDFs, reports) goes straight to the network.
});

// ---- Push notifications (v7.3) ----
self.addEventListener('push', function (event) {
  var d = {};
  try { d = event.data ? event.data.json() : {}; } catch (e) { d = { title: 'সম্মিলিত প্রয়াস', body: event.data ? event.data.text() : '' }; }
  event.waitUntil(self.registration.showNotification(d.title || 'সম্মিলিত প্রয়াস', {
    body: d.body || '', icon: '/static/icons/icon-192.png', badge: '/static/icons/icon-192.png',
    data: { url: d.url || '/pay' }, tag: d.url || 'sp'
  }));
});
self.addEventListener('notificationclick', function (event) {
  event.notification.close();
  var url = (event.notification.data && event.notification.data.url) || '/pay';
  event.waitUntil(self.clients.matchAll({ type: 'window', includeUncontrolled: true }).then(function (list) {
    for (var i = 0; i < list.length; i++) {
      if ('focus' in list[i]) { list[i].navigate(url); return list[i].focus(); }
    }
    return self.clients.openWindow(url);
  }));
});
