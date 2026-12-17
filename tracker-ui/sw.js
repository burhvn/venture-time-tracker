/* Tracker service worker (A.L.I Still). Offline app shell; live data always from the network.
   Same-origin files are network-first so updates land at once; fonts are cache-first. */
const CACHE = 'tracker-still-v8';
const ASSETS = ['./', './index.html', './still.css', './ali-keys.js', './config.js', './dedupe.js', './manifest.webmanifest',
  './icons/favicon.svg', './icons/favicon-32.png', './icons/favicon-16.png', './icons/icon.svg',
  './icons/icon-192.png', './icons/icon-512.png', './icons/icon-maskable-512.png', './icons/apple-touch-icon.png'];

self.addEventListener('install', e => {
  e.waitUntil(caches.open(CACHE).then(c => c.addAll(ASSETS)).catch(() => {}).then(() => self.skipWaiting()));
});
self.addEventListener('activate', e => {
  e.waitUntil(caches.keys()
    .then(ks => Promise.all(ks.filter(k => k !== CACHE).map(k => caches.delete(k))))
    .then(() => self.clients.claim()));
});
self.addEventListener('fetch', e => {
  const req = e.request;
  if (req.method !== 'GET') return;
  const url = new URL(req.url);
  if (/\/api\//.test(url.pathname) || /\.json$/.test(url.pathname)) return;   // live data: never cached
  if (url.origin === location.origin) {
    e.respondWith(fetch(req).then(r => {
      if (r && r.ok) { const cp = r.clone(); caches.open(CACHE).then(c => c.put(req, cp)); }
      return r;
    }).catch(() => caches.match(req).then(m => m || caches.match('./index.html'))));
    return;
  }
  e.respondWith(caches.match(req).then(hit => hit || fetch(req).then(r => {
    if (r && (r.ok || r.type === 'opaque')) { const cp = r.clone(); caches.open(CACHE).then(c => c.put(req, cp)); }
    return r;
  }).catch(() => hit)));
});
