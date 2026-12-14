// Only cache the public Next shell and its assets. A player's projection never enters Cache Storage.
const name = "moon-table-shell-v1";
const table = /^\/(?:table\/[0-9a-f-]{36}|room\/[0-9a-f-]{36}\/play)$/i;
const asset = /^\/(?:_next\/static\/|moon\/)/;
self.addEventListener("install", (e) => e.waitUntil(self.skipWaiting()));
self.addEventListener("activate", (e) => e.waitUntil(self.clients.claim()));
self.addEventListener("message", (e) => {
  if (e.data?.type !== "prepare" || !table.test(e.data.path)) return;
  e.waitUntil(
    (async () => {
      try {
        const cache = await caches.open(name);
        const shell = await fetch(e.data.path, { credentials: "omit", cache: "no-store" });
        if (!shell.ok || !shell.headers.get("content-type")?.includes("text/html")) throw Error();
        const html = await shell.clone().text();
        const paths = new Set([
          ...e.data.assets,
          ...Array.from(html.matchAll(/(?:src|href)="(\/_next\/static\/[^"]+)"/g), (m) => m[1]),
        ]);
        await Promise.all(
          [...paths]
            .filter((path) => asset.test(path))
            .map(async (path) => {
              if (await cache.match(path)) return;
              const res = await fetch(path, { credentials: "omit" });
              if (!res.ok) throw Error();
              await cache.put(path, res);
            }),
        );
        await cache.put(e.data.path, shell);
        const entries = await cache.keys();
        const pages = entries.filter((request) => table.test(new URL(request.url).pathname));
        // Keep the last three page shells. Responses contain no game state.
        await Promise.all(pages.slice(0, -3).map((request) => cache.delete(request)));
        e.ports[0].postMessage(true);
      } catch {
        e.ports[0].postMessage(false);
      }
    })(),
  );
});
self.addEventListener("fetch", (e) => {
  const url = new URL(e.request.url);
  if (e.request.method !== "GET" || url.origin !== location.origin) return;
  const navigation = e.request.mode === "navigate" && table.test(url.pathname);
  if (!navigation && !asset.test(url.pathname)) return;
  e.respondWith(
    fetch(e.request).catch(async () => {
      const hit = await (await caches.open(name)).match(navigation ? url.pathname : e.request);
      return hit || Response.error();
    }),
  );
});
