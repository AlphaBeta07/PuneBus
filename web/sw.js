/* PuneBus PWA Service Worker — live feeds and /api/ never cached offline; app shell, MapLibre runtime & static data cached cleanly. */
const C = 'pmpml-v13';
const SHELL = [
  './',
  'manifest.webmanifest',
  'punebus_ui.css',
  'ui_components.js',
  'app.js',
  'live.js',
  'pune_features.js',
  'pune_ai.js',
  'buses.js',
  'iso.js',
  'traffic.js',
  '../assets/busmap/busmap.css',
  '../assets/busmap/busmap.js',
  'pwa/icon-192.png',
  'pwa/icon.svg',
  'data/metro_lines.geojson',
  'data/metro_stations.geojson',
];
self.addEventListener('install', e => {
  e.waitUntil(caches.open(C).then(c => c.addAll(SHELL)).then(() => self.skipWaiting()));
});
self.addEventListener('activate', e => {
  e.waitUntil(caches.keys().then(ks => Promise.all(ks.filter(k => k !== C).map(k => caches.delete(k)))).then(() => self.clients.claim()));
});
self.addEventListener('fetch', e => {
  const r = e.request, u = new URL(r.url);
  if (r.method !== 'GET') return;
  if (u.origin !== location.origin) {
    if (u.hostname === 'cdn.jsdelivr.net' && u.pathname.includes('maplibre-gl')) {
      e.respondWith(caches.match(r).then(hit => hit || fetch(r).then(res => {
        if (res.ok) { const cp = res.clone(); caches.open(C).then(c => c.put(r, cp)); }
        return res;
      })));
    }
    return;
  }
  if (/\/(live|api|rt)\//.test(u.pathname) || u.pathname === '/health' || u.pathname === '/ping') return;
  if (u.searchParams.has('v') || /\/data\//.test(u.pathname)) {
    e.respondWith(caches.match(r, { ignoreSearch: false }).then(hit => hit || fetch(r).then(res => {
      if (res.ok) { const cp = res.clone(); caches.open(C).then(c => c.put(r, cp)); }
      return res;
    }).catch(() => caches.match(r, { ignoreSearch: true }))));
    return;
  }
  e.respondWith(fetch(r).then(res => {
    if (res.ok && (r.mode === 'navigate' || SHELL.some(s => u.pathname.endsWith(s.replace('./', '').replace('../', ''))))) {
      const cp = res.clone(); caches.open(C).then(c => c.put(r.mode === 'navigate' ? './' : r, cp));
    }
    return res;
  }).catch(() => caches.match(r).then(hit => hit || (r.mode === 'navigate' ? caches.match('./') : undefined))));
});
