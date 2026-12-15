// A new release waits for the old tabs to close. Never swap rules under a running match.
const prefix = "moon-pages:" + self.registration.scope + ":";
const cacheName = prefix + VERSION;
// Also remove partial Pyodide downloads from pre-native releases on activation.
const boot = "moon-boot:" + self.registration.scope;

// Cache API hits bypass Request.integrity. Recompute the digest before copying
// anything from a previous release.
async function verifiedCopy(source, url, integrity) {
  const response = await source.match(url);
  if (!response?.ok) return;
  const digest = await crypto.subtle.digest("SHA-256", await response.clone().arrayBuffer());
  if ("sha256-" + btoa(String.fromCharCode(...new Uint8Array(digest))) === integrity) return response;
}
const assets = new Map(
  Object.entries(FILES).map(([path, digest]) => [new URL(path, self.registration.scope).href, digest]),
);
self.addEventListener("install", (event) => {
  event.waitUntil(
    (async () => {
      const cache = await caches.open(cacheName);
      // Only copy a file from a previous release if it belongs to this exact build.
      // Bound parallel fetches and retry a stale HTTP cache once from the network.
      const names = (await caches.keys()).filter(
        (key) => key.startsWith(prefix) && key !== cacheName,
      );
      const previous = await Promise.all(names.map((key) => caches.open(key)));
      const queue = [...assets];
      const tabs = await self.clients.matchAll({ type: "window", includeUncontrolled: true });
      let saved = 0;
      function report() {
        saved++;
        for (const tab of tabs) {
          if (tab.url.startsWith(self.registration.scope))
            tab.postMessage({ type: "moon-cache", saved, total: assets.size });
        }
      }
      async function populate() {
        while (queue.length) {
          const [url, integrity] = queue.pop();
          let reused;
          for (const source of previous) {
            reused = await verifiedCopy(source, url, integrity);
            if (reused) break;
          }
          if (reused) {
            await cache.put(url, reused);
            report();
            continue;
          }
          try {
            await cache.add(new Request(url, { integrity, priority: "low", cache: "force-cache" }));
          } catch {
            // Avoid retrying in the same network burst on small local servers.
            await new Promise((resolve) => setTimeout(resolve, 250));
            await cache.add(new Request(url, { integrity, priority: "low", cache: "reload" }));
          }
          report();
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
        if (key === boot || (key.startsWith(prefix) && key !== cacheName)) await caches.delete(key);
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
