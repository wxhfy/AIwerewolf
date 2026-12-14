import { useEffect, useState } from "react";
import { createRoot } from "react-dom/client";
import Lobby from "../app/page";
import Table from "../app/table/[id]/page";
import Excerpt from "../app/demo/replay/page";
import { prepare } from "./store";
import "./site.css";

function App() {
  const [route, go] = useState(location.hash);
  useEffect(() => {
    const change = () => {
      go(location.hash);
      window.scrollTo(0, 0);
    };
    window.addEventListener("hashchange", change);
    return () => window.removeEventListener("hashchange", change);
  }, []);
  if (route === "#/demo/replay") return <Excerpt />;
  if (/^#\/table\/[0-9a-f-]{36}$/.test(route)) return <Table key={route} />;
  return <Lobby />;
}
createRoot(document.getElementById("root")).render(<App />);
if ("serviceWorker" in navigator) {
  window.addEventListener(
    "moon-ready",
    () => {
      navigator.serviceWorker
        .register("./sw.js", { updateViaCache: "none" })
        .then(() => navigator.serviceWorker.ready)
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
