// A new release waits for the old tabs to close. Never swap rules under a running match.
const prefix = "moon-pages:" + self.registration.scope + ":";
const cacheName = prefix + VERSION;
const assets = new Map(
  Object.entries(FILES).map(([path, digest]) => [new URL(path, self.registration.scope).href, digest]),
);
self.addEventListener("install", (event) => {
  event.waitUntil(
    (async () => {
      const cache = await caches.open(cacheName);
      // Use an already downloaded file only if it belongs to this exact build.
      // Bound parallel fetches and retry a stale HTTP cache once from the network.
      const queue = [...assets];
      async function populate() {
        while (queue.length) {
          const [url, integrity] = queue.pop();
          try {
            await cache.add(new Request(url, { integrity, cache: "force-cache" }));
          } catch {
            await cache.add(new Request(url, { integrity, cache: "reload" }));
          }
        }
      }
      await Promise.all(Array.from({ length: 4 }, populate));
    })(),
  );
});
self.addEventListener("activate", (event) => {
  event.waitUntil(
    (async () => {
      for (const key of await caches.keys()) {
        if (key.startsWith(prefix) && key !== cacheName) await caches.delete(key);
      }
      await self.clients.claim();
    })(),
  );
});
self.addEventListener("fetch", (event) => {
  if (event.request.method !== "GET") return;
  const url = new URL(event.request.url);
  url.hash = "";
  if (event.request.mode === "navigate") url.search = "";
  if (url.href === self.registration.scope) url.pathname += "index.html";
  if (!assets.has(url.href)) return;
  event.respondWith(
    (async () => {
      const cache = await caches.open(cacheName);
      return (await cache.match(url.href)) || fetch(event.request);
    })(),
  );
});
