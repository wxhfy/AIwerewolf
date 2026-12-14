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
  await navigator.serviceWorker.register("/table-offline.js", { scope: "/table/" });
  const { active } = await navigator.serviceWorker.ready;
  if (!active) return;
  const channel = new MessageChannel();
  const path = location.pathname;
  channel.port1.onmessage = (e) => {
    if (location.pathname === path) document.documentElement.dataset.offlineReady = e.data ? "yes" : "no";
    channel.port1.close();
  };
  const assets = performance
    .getEntriesByType("resource")
    .map((item) => new URL(item.name))
    .filter((url) => url.origin === location.origin && /^\/(?:_next\/static\/|moon\/)/.test(url.pathname))
    .map((url) => url.pathname + url.search);
  active.postMessage({ type: "prepare", path, assets }, [channel.port2]);
}
