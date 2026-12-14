// All assets, including Python and the game, are served by this Pages deployment.
importScripts("./pyodide.js");
async function setup() {
  const [runtime, response] = await Promise.all([
    loadPyodide({ indexURL: new URL("./", self.location).href }),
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
