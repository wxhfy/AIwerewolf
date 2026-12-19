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
// The build hashes the entire byte sequence and supplies its ordered slice lengths.
// Store each slice at its original URL, so offline pages use the same asset paths.
async function fetchPack() {
  const response = await fetch(new URL("art.pack", self.registration.scope), {
    integrity: PACK.integrity, priority: "low", cache: "no-store",
  });
  if (!response.ok) return;
  const blob = await response.blob();
  if (blob.size === PACK.files.reduce((sum, [, size]) => sum + size, 0)) return blob;
}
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
      const queue = new Map(assets);
      // Updates reuse verified files instead of downloading unchanged artwork.
      const packed = previous.length ? [] : PACK.files.map(([path, size]) => {
        const url = new URL(path, self.registration.scope).href;
        queue.delete(url);
        return [url, size];
      });
      const pending = [...queue];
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
        while (pending.length) {
          const [url, integrity] = pending.pop();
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
            // The normal navigation caches the document under the directory URL.
            // Reuse that response but keep index.html as the canonical offline key.
            const source = url === self.registration.scope + "index.html" ? self.registration.scope : url;
            const response = await fetch(source, { integrity, priority: "low", cache: "force-cache" });
            if (!response.ok) throw new Error("Missing offline asset");
            await cache.put(url, response);
          } catch {
            // Avoid retrying in the same network burst on small local servers.
            await new Promise((resolve) => setTimeout(resolve, 250));
            await cache.add(new Request(url, { integrity, priority: "low", cache: "reload" }));
          }
          report();
        }
      }
      async function installArt() {
        if (!packed.length) return populate();
        const blob = await fetchPack().catch(() => undefined);
        if (!blob) {
          // A stale or unavailable pack must not prevent a verified file-by-file install.
          for (const [url] of packed) pending.push([url, assets.get(url)]);
          return populate();
        }
        let offset = 0;
        for (const [url, size] of packed) {
          const type = url.endsWith(".woff2") ? "font/woff2" : "image/webp";
          await cache.put(url, new Response(blob.slice(offset, offset + size, type)));
          offset += size;
          report();
        }
        return populate();
      }
      await Promise.all([installArt(), populate(), populate(), populate()]);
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
