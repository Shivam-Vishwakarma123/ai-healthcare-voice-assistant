/* CareVoice Health Safe Service Worker
 * Security invariant: NEVER caches authenticated /api/* responses or Authorization requests.
 * Caches ONLY static UI shell metadata and offline-safe emergency guidance.
 */
const CACHE_NAME = "carevoice-static-v1";
const STATIC_SHELL_URLS = [
  "/manifest.webmanifest",
  "/favicon.svg",
  "/theme-init.js",
  "/offline-emergency.html",
];

self.addEventListener("install", (event) => {
  event.waitUntil(
    caches.open(CACHE_NAME).then((cache) => cache.addAll(STATIC_SHELL_URLS)).catch(() => undefined)
  );
  self.skipWaiting();
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches.keys().then((keys) =>
      Promise.all(keys.filter((key) => key !== CACHE_NAME).map((key) => caches.delete(key)))
    )
  );
  self.clients.claim();
});

self.addEventListener("fetch", (event) => {
  const { request } = event;
  if (request.method !== "GET") return;

  const url = new URL(request.url);
  // Strictly bypass cross-origin, API calls, SSE streams, Vite dev HMR, and any Authorization requests.
  if (
    url.origin !== self.location.origin ||
    url.pathname.startsWith("/api/") ||
    url.pathname.startsWith("/@") ||
    url.pathname.startsWith("/src/") ||
    url.pathname.startsWith("/node_modules/") ||
    request.headers.has("authorization") ||
    request.headers.get("accept")?.includes("text/event-stream")
  ) {
    return;
  }

  // Navigation requests: network-first, falling back to offline-safe emergency guidance page.
  if (request.mode === "navigate") {
    event.respondWith(
      fetch(request).catch(async () => {
        const cached = await caches.match("/offline-emergency.html");
        return cached || Response.error();
      })
    );
    return;
  }

  // Hashed Vite production bundles (/assets/*) and static shell icons/manifest.
  if (STATIC_SHELL_URLS.includes(url.pathname) || url.pathname.startsWith("/assets/")) {
    event.respondWith(
      caches.match(request).then(
        (cached) =>
          cached ||
          fetch(request).then((networkResp) => {
            if (networkResp && networkResp.ok && networkResp.type === "basic") {
              const copy = networkResp.clone();
              caches.open(CACHE_NAME).then((cache) => cache.put(request, copy)).catch(() => undefined);
            }
            return networkResp;
          })
      )
    );
  }
});
