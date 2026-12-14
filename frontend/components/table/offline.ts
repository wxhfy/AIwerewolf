// Private game state stays in this tab, separate from the public offline shell.
export function readSession<T>(key: string): T | undefined {
  try {
    return JSON.parse(sessionStorage.getItem(key) ?? "null") ?? undefined;
  } catch {
    return undefined;
  }
}

export function saveSession(key: string, value?: unknown) {
  try {
    if (value === undefined) sessionStorage.removeItem(key);
    else sessionStorage.setItem(key, JSON.stringify(value));
    return true;
  } catch {
    return false;
  }
}

export async function prepareShell() {
  if (process.env.NODE_ENV !== "production" || !("serviceWorker" in navigator)) return;
  const path = location.pathname;
  // The original document can still be / or /arena after a client-side transition.
  // navigator.serviceWorker.ready would wait for that document's scope indefinitely.
  const registration = await navigator.serviceWorker.register("/table-offline.js", {
    scope: path.startsWith("/room/") ? "/room/" : "/table/",
  });
  const worker = registration.installing || registration.waiting || registration.active;
  if (!worker) return;
  if (worker.state !== "activated") {
    await new Promise<void>((resolve, reject) => {
      function check() {
        if (worker?.state !== "activated" && worker?.state !== "redundant") return;
        worker.removeEventListener("statechange", check);
        if (worker.state === "activated") resolve();
        else reject(Error("离线服务已更换"));
      }
      worker.addEventListener("statechange", check);
      check();
    });
  }
  if (path !== location.pathname) return;
  const channel = new MessageChannel();
  channel.port1.onmessage = (e) => {
    if (location.pathname === path) document.documentElement.dataset.offlineReady = e.data ? "yes" : "no";
    channel.port1.close();
  };
  const assets = performance
    .getEntriesByType("resource")
    .map((item) => new URL(item.name))
    .filter((url) => url.origin === location.origin && /^\/(?:_next\/static\/|moon\/)/.test(url.pathname))
    .map((url) => url.pathname + url.search);
  for (const img of document.querySelectorAll<HTMLImageElement>(".seat img")) {
    const src = img.getAttribute("src");
    if (src?.startsWith("/moon/")) assets.push(src);
  }
  for (const layer of ["paper", "sunrise", "nightfall", "pines", "river-mist", "dawn", "nocturne"])
    assets.push("/moon/" + layer + ".webp");
  assets.push("/moon/hand.woff2");
  worker.postMessage({ type: "prepare", path, assets }, [channel.port2]);
}
