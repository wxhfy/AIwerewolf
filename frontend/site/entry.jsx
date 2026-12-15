import { useEffect, useState } from "react";
import { flushSync } from "react-dom";
import { createRoot } from "react-dom/client";
import Lobby from "../app/page";
import Table from "../app/table/[id]/page";
import Excerpt from "../app/demo/replay/page";
import { prepare } from "./store";
import "./site.css";

function App() {
  useEffect(() => { window.arrival.mounted(); }, []);
  const [route, go] = useState(location.hash);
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
  if (route === "#/demo/replay") return <Excerpt />;
  if (/^#\/table\/[0-9a-f-]{36}$/.test(route)) return <Table key={route} />;
  return <Lobby />;
}
window.villageStyle.then(() => createRoot(document.getElementById("root")).render(<App />));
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
  window.addEventListener(
    "moon-ready",
    () => {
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
    },
    { once: true },
  );
}
prepare();
