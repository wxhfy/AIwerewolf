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
async function fetchPack(pack) {
  const response = await fetch(new URL(pack.path, self.registration.scope), {
    integrity: pack.integrity, priority: "low", cache: "no-store", signal: AbortSignal.timeout?.(120_000),
  });
  if (!response.ok) return;
  const blob = await response.blob();
  if (blob.size === pack.files.reduce((sum, [, size]) => sum + size, 0)) return blob;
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
      // 同版本上次中断留下的文件也必须逐项校验，不能仅凭缓存名判定完整。
      if ((await cache.keys()).length) previous.unshift(cache);
      const queue = new Map(assets);
      // Updates reuse verified files instead of downloading unchanged artwork.
      const packs = previous.length ? [] : PACKS;
      for (const pack of packs) {
        for (const [path] of pack.files) queue.delete(new URL(path, self.registration.scope).href);
      }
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
      const jobs = packs.map(installArt);
      const loading = new Set(jobs);
      async function populate(job) {
        if (job) {
          await job;
          loading.delete(job);
        }
        while (pending.length || loading.size) {
          // 其他包仍可能失败并补入散件。空闲位置等任意一包完成后再检查队列。
          if (!pending.length) {
            await Promise.race(loading);
            continue;
          }
          const [url, integrity] = pending.pop();
          let savedCopy = false;
          for (const source of previous) {
            const reused = await verifiedCopy(source, url, integrity);
            if (!reused) continue;
            if (source !== cache) await cache.put(url, reused);
            savedCopy = true;
            break;
          }
          if (savedCopy) {
            report();
            continue;
          }
          try {
            // The normal navigation caches the document under the directory URL.
            // Reuse that response but keep index.html as the canonical offline key.
            const source = url === self.registration.scope + "index.html" ? self.registration.scope : url;
            const response = await fetch(source, {
              integrity, priority: "low", cache: "force-cache", signal: AbortSignal.timeout?.(45_000),
            });
            if (!response.ok) throw new Error("Missing offline asset");
            await cache.put(url, response);
          } catch {
            // Avoid retrying in the same network burst on small local servers.
            await new Promise((resolve) => setTimeout(resolve, 250));
            await cache.add(new Request(url, {
              integrity, priority: "low", cache: "reload", signal: AbortSignal.timeout?.(90_000),
            }));
          }
          report();
        }
      }
      async function installArt(pack) {
        const blob = await fetchPack(pack).catch(() => undefined);
        let offset = 0;
        for (const [path, size] of pack.files) {
          const url = new URL(path, self.registration.scope).href;
          if (!blob) {
            // 只把失败组放回逐项校验队列，已通过的组无需重传。
            pending.push([url, assets.get(url)]);
            continue;
          }
          const type = url.endsWith(".txt") ? "text/plain;charset=utf-8" : url.endsWith(".woff2") ? "font/woff2" : "image/webp";
          await cache.put(url, new Response(blob.slice(offset, offset + size, type)));
          offset += size;
          report();
        }
      }
      // 包和散件共享四个位置。升级时没有整包，四路直接检查旧文件。
      await Promise.all(Array.from({ length: 4 }, (_, i) => populate(jobs[i])));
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
