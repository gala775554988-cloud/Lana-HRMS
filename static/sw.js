/* MADAR HR service worker.
   Caches ONLY public shell assets (CSS/JS/fonts/icons/manifest).
   API responses, employee data and anything authenticated are NEVER
   cached: /api/* always goes to the network, and navigations are
   network-first with the cached shell as an offline fallback. */
const CACHE = "tanawul-shell-v7";
const SHELL = [
  "/",
  "/manifest.webmanifest",
  "/static/tokens.css",
  "/static/app.css",
  "/static/icons.js",
  "/static/views.js",
  "/static/ui-data.js",
  "/static/ui.js",
  "/static/app.js",
  "/static/pwa.js",
  "/static/icons/icon-192.png",
  "/static/icons/icon-512.png",
  "/static/icons/apple-touch-icon.png",
];

self.addEventListener("install", (event) => {
  event.waitUntil(
    caches
      .open(CACHE)
      .then((cache) => cache.addAll(SHELL))
      .then(() => self.skipWaiting()),
  );
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches
      .keys()
      .then((keys) =>
        Promise.all(keys.filter((k) => k !== CACHE).map((k) => caches.delete(k))),
      )
      .then(() => self.clients.claim()),
  );
});

self.addEventListener("fetch", (event) => {
  const url = new URL(event.request.url);
  if (event.request.method !== "GET" || url.origin !== self.location.origin) return;
  // Never cache API/private data.
  if (url.pathname.startsWith("/api/")) return;
  if (event.request.mode === "navigate") {
    event.respondWith(
      fetch(event.request)
        .then((response) => {
          const copy = response.clone();
          caches.open(CACHE).then((cache) => cache.put("/", copy));
          return response;
        })
        .catch(() => caches.match("/")),
    );
    return;
  }
  if (url.pathname.startsWith("/static/") || url.pathname === "/manifest.webmanifest") {
    // Network-first so a fresh deploy is never masked by stale shell;
    // cache is only the offline fallback. Fonts/icons are immutable.
    const immutable = /\.(woff2|png)$/.test(url.pathname);
    event.respondWith(
      caches.match(event.request, { ignoreSearch: true }).then((cached) => {
        if (immutable && cached) return cached;
        return fetch(event.request)
          .then((response) => {
            if (response.ok) {
              const copy = response.clone();
              caches.open(CACHE).then((cache) => cache.put(event.request, copy));
            }
            return response;
          })
          .catch(() => cached);
      }),
    );
  }
});
