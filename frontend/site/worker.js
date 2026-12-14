import initDecoder, { decompress } from "brotli-dec-wasm/web";

// A first visit can have HTTP caching disabled. Share the engine
// responses with the installer, which checks their digests before use.
async function download(url, options) {
  const response = await fetch(url, options);
  if (!response.ok) throw new Error("Engine asset unavailable");
  if (!navigator.serviceWorker?.controller && self.caches) {
    const copy = response.clone();
    caches.open("moon-boot:" + new URL("./", self.location).href)
      .then((cache) => cache.put(response.url, copy))
      .catch(() => {}); // Insufficient storage should not prevent online play.
  }
  return response;
}

async function setup() {
  // Pyodide logs some streaming failures without rejecting loadPyodide.
  // Surface interrupted downloads immediately so the next click can retry.
  let fail;
  const interrupted = new Promise((_, reject) => { fail = reject; });
  installRuntime(async (url, options) => {
    try {
      const path = new URL(url, self.location).pathname;
      if (path.endsWith("/pyodide.asm.wasm")) {
        const [bytes] = await Promise.all([
          download("./engine.bin").then((response) => response.arrayBuffer()),
          initDecoder({ module_or_path: download("./decoder.wasm") }),
        ]);
        const wasm = decompress(new Uint8Array(bytes));
        return new Response(wasm, { headers: { "Content-Type": "application/wasm" } });
      }
      if (path.endsWith("/python_stdlib.zip")) return await download(url, options);
      return await fetch(url, options);
    } catch (error) {
      fail(error);
      throw error;
    }
  });
  const [runtime, response] = await Promise.all([
    Promise.race([loadPyodide({ indexURL: new URL("./", self.location).href }), interrupted]),
    fetch("./rules.zip"),
  ]);
  if (!response.ok) throw Error();
  runtime.unpackArchive(await response.arrayBuffer(), "zip");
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
