import { apiUrl } from "./api";

export type Viewer = { user_id: string; kind: string };
let pending: Promise<Viewer> | undefined;
export function getViewer(): Promise<Viewer> {
  if (!pending)
    pending = fetch(apiUrl("/api/v1/me"), { cache: "no-store", signal: AbortSignal.timeout(6000) })
      .then(async (response) => {
        if (!response.ok) throw Error("无法确认访客");
        const viewer: Viewer = await response.json();
        if (!viewer.user_id) throw Error("缺少访客编号");
        try {
          const previous = sessionStorage.getItem("moon.reader");
          if (previous && previous !== viewer.user_id) {
            for (const key of Object.keys(sessionStorage)) {
              if (key.startsWith("moon.")) sessionStorage.removeItem(key);
            }
          }
          sessionStorage.setItem("moon.reader", viewer.user_id);
        } catch {
          /* Storage is optional. Authorization is checked by the server. */
        }
        return viewer;
      })
      .finally(() => {
        pending = undefined;
      });
  return pending;
}

// A local desktop start can attach its unowned room once. Never put the ticket in a request URL.
let landing: { room: string; done: Promise<void> } | undefined;
export async function enterRoom(room: string) {
  const ticket = new URLSearchParams(location.hash.slice(1)).get("local");
  if (ticket) {
    history.replaceState(history.state, "", location.pathname + location.search);
    const done = getViewer().then(async () => {
      const response = await fetch(apiUrl("/api/v1/local-view"), {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ room, ticket }),
        signal: AbortSignal.timeout(10000),
      });
      if (!response.ok && response.status !== 404) throw Error("无法绑定本机对局");
    });
    landing = { room, done };
  }
  if (landing?.room === room) {
    const current = landing;
    try {
      await current.done;
    } finally {
      if (landing === current) landing = undefined;
    }
  } else await getViewer();
}
