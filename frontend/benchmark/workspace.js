// The server derives the workspace exclusively from the session cookie.
// The page stamp only rejects stale tabs after an account/workspace switch.
const stamp = document.querySelector('meta[name="workspace"]')?.content;
const channel = new BroadcastChannel("benchmark-workspace");
function reset() {
  document.documentElement.hidden = true;
  location.replace("/");
}
channel.onmessage = reset;
export function switchWorkspace() {
  channel.postMessage("changed");
  reset();
}
export async function workspaceFetch(path, config = {}) {
  const headers = new Headers(config.headers);
  if (stamp) headers.set("X-Workspace-Stamp", stamp);
  const response = await fetch(path, { ...config, headers });
  if (response.status === 412 || response.headers.get("X-Session-Expired")) {
    reset();
    throw Error("工作区已切换。");
  }
  return response;
}
window.addEventListener("pageshow", (e) => {
  if (e.persisted) reset();
});
document.addEventListener("visibilitychange", () => {
  if (!document.hidden) workspaceFetch("/account").catch(() => {});
});
