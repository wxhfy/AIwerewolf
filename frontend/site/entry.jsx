import { useEffect, useState } from "react";
import { flushSync } from "react-dom";
import { createRoot } from "react-dom/client";
import ClaimsCase from "./ClaimsCase";
import Lobby from "../app/page";
import Table from "../app/table/[id]/page";
import Excerpt from "../app/demo/replay/page";
import { prepare } from "./store";
import "./site.css";

const rulesReady = new Promise(resolve => window.addEventListener("moon-ready", resolve, { once: true }));
let brush;
function loadTitle() {
  if (brush) return brush;
  const title = new Image();
  title.fetchPriority = "high";
  title.src = "./moon/title.webp";
  brush = title.decode().then(() => {
    document.documentElement.style.setProperty("--village-title", 'url("./moon/title.webp")');
  }).catch(() => { brush = undefined; }); // Keep the inline lettering. Retry on return.
  return brush;
}
function App() {
  const [route, go] = useState(location.hash);
  useEffect(() => {
    window.arrival.mounted();
    window.dispatchEvent(new Event("moon-mounted"));
  }, []);
  useEffect(() => {
    rulesReady.then(() => {
      if (document.querySelector(".menu")) loadTitle();
    });
  }, [route]);
  useEffect(() => {
    const change = () => {
      const route = location.hash;
      const swap = () => {
        if (route !== location.hash) return;
        flushSync(() => go(route));
        window.scrollTo(0, 0);
      };
      if (document.startViewTransition && !matchMedia("(prefers-reduced-motion: reduce)").matches)
        document.startViewTransition(swap);
      else swap();
    };
    window.addEventListener("hashchange", change);
    return () => window.removeEventListener("hashchange", change);
  }, []);
  if (route === "#/case/claims") return <ClaimsCase />;
  if (route === "#/demo/replay") return <Excerpt />;
  if (/^#\/table\/[0-9a-f-]{36}$/.test(route)) return <Table key={route} />;
  return <Lobby />;
}
createRoot(document.getElementById("root")).render(<App />);
// A fast worker can finish before the lobby mounts. Give the visible images the
// connection first, without making offline installation depend on a stuck image.
const lobbyMounted = new Promise(resolve => window.addEventListener("moon-mounted", resolve, { once: true }));
const firstView = Promise.all([rulesReady, lobbyMounted]).then(() => {
  if (!("serviceWorker" in navigator) || navigator.serviceWorker.controller || !document.querySelector(".menu")) return;
  const ink = new Image();
  ink.src = "./moon/ink.webp";
  return Promise.race([
    Promise.allSettled([loadTitle(), ink.decode(), document.fonts.ready]),
    new Promise(resolve => setTimeout(resolve, 5000)),
  ]);
});
if ("serviceWorker" in navigator) {
  navigator.serviceWorker.addEventListener("message", ({ data, source }) => {
    // Activation can overtake queued install messages. Accept the current worker's last
    // update, but never let a waiting release change an active game's progress.
    if (data?.type !== "moon-cache") return;
    const controller = navigator.serviceWorker.controller;
    if (controller && controller !== source) return;
    const progress = data.saved + "/" + data.total;
    document.documentElement.style.setProperty("--cache-progress", JSON.stringify(progress));
    document.documentElement.dataset.offlineProgress = progress;
  });
  firstView.then(() => {
    navigator.serviceWorker
      .register("./sw.js", { updateViaCache: "none" })
      .then((registration) => {
        // ready never rejects if an initial installation fails.
        const installing = registration.installing;
        if (!registration.active && installing) {
          installing.addEventListener("statechange", () => {
            if (installing.state === "redundant" && !navigator.serviceWorker.controller)
              document.documentElement.dataset.offlineReady = "no";
          });
        }
        return navigator.serviceWorker.ready;
      })
      .then(() => {
        const ready = () => {
          document.documentElement.dataset.offlineReady = "yes";
        };
        if (navigator.serviceWorker.controller) ready();
        else navigator.serviceWorker.addEventListener("controllerchange", ready, { once: true });
      })
      .catch(() => {
        document.documentElement.dataset.offlineReady = "no";
      });
  });
}
prepare();
