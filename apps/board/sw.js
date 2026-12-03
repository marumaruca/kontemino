// kontemino service worker: lets the installed app start offline.
// The page itself is fetched network-first so a new release shows up on the next launch;
// when offline (or the network is slow) the last cached copy is used and refreshed in the background.
const CACHE = 'kontemino-v1';
const CORE = ['./', './manifest.webmanifest', './icons/icon-192.png', './icons/icon-512.png', './icons/apple-touch-icon.png', './icons/favicon-32.png'];
const NET_TIMEOUT = 3000;

self.addEventListener('install', e => {
  e.waitUntil(caches.open(CACHE).then(c => c.addAll(CORE.map(u => new Request(u, { cache: 'reload' })))).then(() => self.skipWaiting()));
});

self.addEventListener('activate', e => {
  e.waitUntil(caches.keys().then(ks => Promise.all(ks.filter(k => k !== CACHE).map(k => caches.delete(k)))).then(() => self.clients.claim()));
});

function save(req, res){
  if (res && (res.ok || res.type === 'opaque')) { const copy = res.clone(); caches.open(CACHE).then(c => c.put(req, copy)); }
  return res;
}

self.addEventListener('fetch', e => {
  const req = e.request;
  if (req.method !== 'GET') return;
  const url = new URL(req.url);
  const isPage = req.mode === 'navigate' || (url.origin === location.origin && /\/(index\.html)?$/.test(url.pathname));
  if (isPage) {
    // network-first with a timeout, falling back to the cached page
    e.respondWith((async () => {
      const home = self.registration.scope;
      const net = fetch(req.url, { cache: 'no-cache' }).then(async r => {
        // Safari refuses redirected responses for navigations, so rebuild them
        if (r.redirected) r = new Response(await r.blob(), { status: r.status, statusText: r.statusText, headers: r.headers });
        if (r.ok && url.origin === location.origin) save(new Request(home), r);
        return r;
      });
      const cached = await caches.match(home);
      if (!cached) return net;
      const timer = new Promise(res => setTimeout(() => res(cached), NET_TIMEOUT));
      return Promise.race([net.catch(() => cached), timer]);
    })());
    return;
  }
  // fonts and our own static files: cache first, refresh in the background
  if (url.origin === location.origin || url.hostname === 'fonts.googleapis.com' || url.hostname === 'fonts.gstatic.com') {
    e.respondWith(caches.match(req).then(hit => {
      const net = fetch(req).then(r => save(req, r)).catch(() => hit);
      return hit || net;
    }));
  }
});
