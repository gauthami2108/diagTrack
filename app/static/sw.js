// DiagTrack Service Worker
const CACHE_NAME = 'diagtrack-shell-v2';
const PRECACHE_URLS = [
  '/static/css/app.css',
  '/static/js/app.js',
  '/static/icons.svg',
  '/static/img/brand-mark.svg',
  '/static/manifest.json',
  '/static/fonts/ibm-plex-sans-latin-400-normal.woff2',
  '/static/fonts/ibm-plex-sans-latin-500-normal.woff2',
  '/static/fonts/ibm-plex-sans-latin-600-normal.woff2'
];

self.addEventListener('install', (event) => {
  event.waitUntil(
    caches.open(CACHE_NAME).then((cache) => {
      return cache.addAll(PRECACHE_URLS).catch((err) => {
        console.warn('DiagTrack precache error:', err);
      });
    }).then(() => self.skipWaiting())
  );
});

self.addEventListener('activate', (event) => {
  event.waitUntil(
    caches.keys().then((keys) => {
      return Promise.all(
        keys.map((key) => {
          if (key !== CACHE_NAME) {
            return caches.delete(key);
          }
        })
      );
    }).then(() => self.clients.claim())
  );
});

self.addEventListener('fetch', (event) => {
  const req = event.request;
  if (req.method !== 'GET') return;

  const url = new URL(req.url);

  // For static assets: cache-first with network fallback
  if (url.pathname.startsWith('/static/')) {
    event.respondWith(
      caches.match(req).then((cached) => {
        if (cached) return cached;
        return fetch(req).then((res) => {
          if (res.ok && res.type === 'basic') {
            const clone = res.clone();
            caches.open(CACHE_NAME).then((c) => c.put(req, clone));
          }
          return res;
        });
      })
    );
    return;
  }

  // Page navigations always go to the network. A saved copy of a page could be an old sign-in form whose security
  // token no longer matches, which then fails with "CSRF verification failed". Offline, say so plainly instead.
  if (req.mode === 'navigate') {
    event.respondWith(
      fetch(req).catch(() => new Response(
        '<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">' +
        '<title>Offline</title><body style="font-family:sans-serif;max-width:32rem;margin:15vh auto;padding:0 1rem">' +
        '<h1>No connection</h1><p>DiagTrack cannot be reached right now. Check your network and try again.</p>' +
        '<p><a href="/">Try again</a></p></body>',
        { status: 503, headers: { 'Content-Type': 'text/html; charset=utf-8' } }))
    );
  }
});
