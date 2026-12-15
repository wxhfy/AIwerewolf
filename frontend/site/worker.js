import initDecoder, { decompress } from "brotli-dec-wasm/web";

const files = BOOT_FILES;
const total = Object.values(files).reduce((sum, file) => sum + file.size, 0);
let received = 0;
let last = -1;
function advance(bytes) {
  received += bytes;
  const percent = Math.floor(100 * received / total);
  if (percent === last) return;
  last = percent;
  postMessage({ progress: { received, total } });
}

// On an interrupted first visit, keep only verified parts. Installation also
// verifies the bytes before copying them to the versioned offline cache.
let cache;
const previous = new Map();
async function valid(bytes, integrity) {
  const hash = new Uint8Array(await crypto.subtle.digest("SHA-256", bytes));
  return "sha256-" + btoa(String.fromCharCode(...hash)) === integrity;
}
async function download(name) {
  const url = new URL(name, self.location).href;
  const { size, integrity } = files[name];
  const cached = previous.get(name);
  previous.delete(name);
  if (cached) {
    const bytes = await cached.arrayBuffer().catch(() => null);
    if (bytes && await valid(bytes, integrity)) {
      advance(size);
      return new Uint8Array(bytes);
    }
  }
  const response = await fetch(url);
  if (!response.ok) throw new Error("Engine asset unavailable");
  const bytes = new Uint8Array(size);
  const reader = response.body.getReader();
  let offset = 0;
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    bytes.set(value, offset);
    offset += value.length;
    advance(value.length);
  }
  if (offset !== size || !await valid(bytes, integrity)) throw new Error("Engine asset incomplete");
  if (cache) {
    const headers = { "Content-Type": response.headers.get("Content-Type") || "application/octet-stream" };
    await cache.put(url, new Response(bytes, { headers })).catch(() => {});
  }
  return bytes;
}

async function setup() {
  // Resolve cache lookups together, before importScripts can block this worker.
  if (!navigator.serviceWorker?.controller && self.caches) {
    cache = await caches.open("moon-boot:" + new URL("./", self.location).href).catch(() => null);
    if (cache) await Promise.all(Object.keys(files).map(async name => {
      const response = await cache.match(new URL(name, self.location).href).catch(() => null);
      if (response) previous.set(name, response);
    }));
  }
  // Start all requests before Pyodide synchronously imports its JS bridge.
  const decoder = download("decoder.wasm").then(bytes => initDecoder({ module_or_path: bytes }));
  const wasm = Promise.all([decoder, ...ENGINE_PARTS.map(download)]).then(([, ...parts]) => {
    const packed = new Uint8Array(parts.reduce((n, part) => n + part.length, 0));
    let offset = 0;
    for (const part of parts) {
      packed.set(part, offset);
      offset += part.length;
    }
    return decompress(packed);
  });
  const library = Promise.all([decoder, download("stdlib.bin")]).then(([, bytes]) => decompress(bytes));
  const rules = download("rules.zip");
  installRuntime(async (url, options) => {
    const path = new URL(url, self.location).pathname;
    if (path.endsWith("/pyodide.asm.wasm"))
      return new Response(await wasm, { headers: { "Content-Type": "application/wasm" } });
    if (path.endsWith("/python_stdlib.zip")) return new Response(await library);
    return fetch(url, options);
  });
  // Observe downloads directly, even when Pyodide merely logs a streaming failure.
  const [runtime, archive] = await Promise.all([
    loadPyodide({ indexURL: new URL("./", self.location).href }), rules, wasm, library,
  ]);
  runtime.unpackArchive(archive, "zip");
  return runtime.runPython(`
import json
from backend.application.matches.quick import QuickTable
def play(serialized):
    return json.dumps(QuickTable(**json.loads(serialized)).play_turn(), ensure_ascii=False)
play
`);
}
const engine = setup();
engine
  .then(() => postMessage({ ready: true }))
  .catch(() => postMessage({ error: "引擎未能加载，请检查网络后刷新。" }));
self.onmessage = async ({ data }) => {
  try {
    const play = await engine;
    const result = JSON.parse(play(JSON.stringify(data.game)));
    postMessage({ id: data.id, result });
  } catch {
    postMessage({ id: data.id, error: "无法还原这一局，请回村重新开局。" });
  }
};
