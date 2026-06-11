const CACHE_NAME = 'clemmoh-cache-v1';
const PRECACHE_URLS = [
  '/static/assets/css/theme.min.css',
  '/static/assets/css/user.min.css',
  '/static/assets/img/icons/spot-illustrations/bg-shape.png',
  '/static/assets/img/icons/spot-illustrations/shape-1.png',
  '/static/web_files/img/clemmoh-loans-white.png'
];

self.addEventListener('install', event => {
  event.waitUntil(
    caches.open(CACHE_NAME)
      .then(cache => cache.addAll(PRECACHE_URLS))
      .then(() => self.skipWaiting())
  );
});

self.addEventListener('activate', event => {
  event.waitUntil(
    caches.keys().then(keys => Promise.all(
      keys.filter(k => k !== CACHE_NAME).map(k => caches.delete(k))
    ))
  );
  self.clients.claim();
});

self.addEventListener('fetch', event => {
  // Only handle GET requests
  if (event.request.method !== 'GET') return;

  event.respondWith(
    caches.match(event.request).then(cached => {
      const networkFetch = fetch(event.request).then(response => {
        // Update cache with new response when successful
        if (response && response.status === 200 && response.type === 'basic') {
          const respClone = response.clone();
          caches.open(CACHE_NAME).then(cache => cache.put(event.request, respClone));
        }
        return response;
      }).catch(() => cached);

      // Return cached response immediately if present, else fall back to network
      return cached || networkFetch;
    })
  );
});
