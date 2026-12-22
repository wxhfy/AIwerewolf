import { openDB } from "idb";
import { TableError } from "../components/table/errors";

export const browserOnly = true;
export async function modelOpponentAvailable() {
  return false;
}
// Opening IndexedDB can throw synchronously. Keep the lobby and replay independent of storage.
let connection;
async function database() {
  connection ??= openDB("moon-pages-" + location.pathname.replace(/index\.html$/, ""), 1, {
    upgrade(db) {
      db.createObjectStore("profile");
      db.createObjectStore("tables", { keyPath: "id" }).createIndex("created", "created");
    },
  }).catch(error => {
    connection = undefined;
    throw error;
  });
  return connection;
}
export async function getViewer() {
  try {
    const db = await database();
    const tx = db.transaction("profile", "readwrite");
    let user_id = await tx.store.get("guest");
    if (!user_id) {
      user_id = crypto.randomUUID();
      await tx.store.put(user_id, "guest");
    }
    await tx.done;
    sessionStorage.setItem("moon.reader", "pages:" + user_id);
    return { kind: "guest", user_id };
  } catch {
    throw new TableError(503, "无法保存对局，请允许浏览器使用本地存储后重试。");
  }
}

const pending = new Map();
let worker;
let serial = 0;
let loadingTimer;
let ready = false;
let waiting;
function failed() {
  clearTimeout(loadingTimer);
  ready = false;
  worker?.terminate();
  worker = undefined;
  document.documentElement.dataset.engine = "failed";
  waiting?.reject(new TableError(503, "加载中断，请检查网络后重试。"));
  waiting = undefined;
  window.arrival.update("failed");
  for (const { reject } of pending.values()) reject(new TableError(503, "加载失败，请联网后重试。"));
  pending.clear();
}
export function prepare() {
  if (worker) return;
  document.documentElement.dataset.engine = "loading";
  window.arrival.update("loading");
  // Starting a worker on a cold connection can take longer than a move.
  const early = window.earlyEngine;
  delete window.earlyEngine;
  try {
    worker = early?.worker ?? new Worker("./worker.js");
  } catch {
    failed();
    return;
  }
  loadingTimer = setTimeout(failed, 10 * 60 * 1000);
  worker.onerror = failed;
  worker.onmessage = ({ data }) => {
    if (data.ready) {
      clearTimeout(loadingTimer);
      ready = true;
      for (const task of pending.values()) task.start();
      document.documentElement.dataset.engine = "ready";
      window.arrival.update("ready");
      waiting?.resolve(true);
      waiting = undefined;
      window.dispatchEvent(new Event("moon-ready"));
      return;
    }
    if (!data.id) return failed();
    const task = pending.get(data.id);
    if (!task) return;
    pending.delete(data.id);
    if (data.error) task.reject(new TableError(422, data.error));
    else task.resolve(data.result);
  };
  if (early?.data) worker.onmessage({ data: early.data });
}
// Only queue the intent. Cancellation never creates or persists a table.
export async function waitForTable() {
  prepare();
  if (!worker) throw new TableError(503, "此浏览器暂时无法启动牌桌。");
  if (ready) return true;
  return new Promise((resolve, reject) => {
    waiting = { resolve, reject };
    window.arrival.queue(() => {
      waiting = undefined;
      resolve(false);
    });
  });
}
function simulate(game, branch) {
  prepare();
  if (!worker) return Promise.reject(new TableError(503, "此浏览器暂时无法启动牌桌。"));
  const id = ++serial;
  let timeout;
  return new Promise((resolve, reject) => {
    function start() {
      timeout = setTimeout(failed, 90000);
      worker.postMessage({ id, game, branch });
    }
    pending.set(id, { resolve, reject, start });
    if (ready) start();
  }).finally(() => clearTimeout(timeout));
}

function required(record) {
  if (!record) throw new TableError(404, "当前浏览器找不到这场对局。");
  return record;
}
export async function load(id) {
  return required(await (await database()).get("tables", id)).table;
}
export async function compareBranches(id, vote_seq, target, plan) {
  const { game, table } = required(await (await database()).get("tables", id));
  return simulate(game, { table, vote_seq, target, plan });
}
function alreadyApplied(record, command) {
  if (required(record).table.revision === command.revision) return false;
  const move = record.game.moves[command.revision];
  if (move && move.option === command.option && move.speech === command.speech) return true;
  throw new TableError(409, "另一标签页已行动，已为你同步最新进度。");
}
export async function post(path, payload) {
  const db = await database();
  if (!path) {
    const { mode, count, role = null } = payload;
    const id = crypto.randomUUID();
    const game = {
      mode,
      count,
      role,
      seed: crypto.getRandomValues(new Uint32Array(1))[0],
      bot_version: 10,
      moves: [],
    };
    await saveNew(db, id, game);
    return { id };
  }
  const id = path.split("/")[1];
  const record = await db.get("tables", id);
  if (alreadyApplied(record, payload)) return;
  const { option, speech } = payload;
  record.game.moves.push({ option, speech });
  const next = await simulate(record.game);
  // A new release may change the engine. Do not overwrite previously observed evidence.
  if (
    JSON.stringify(next.events.slice(0, record.table.events.length)) !== JSON.stringify(record.table.events)
  )
    throw new TableError(409, "当前规则无法还原旧局，已保留原始记录。请回村新开一局。");
  // Simulation runs outside IndexedDB. Validate again inside the serialized write.
  const tx = db.transaction("tables", "readwrite");
  if (!alreadyApplied(await tx.store.get(id), payload)) await tx.store.put({ ...record, table: next });
  await tx.done;
}

// A public scenario chooses an immutable opening, never a supplied seat, state or outcome.
// Normal play and practice share the same replay, validation and retention limits.
export async function startClaimsCase() {
  const db = await database();
  const id = crypto.randomUUID();
  const game = {
    mode: "play", count: 9, role: "Villager", seed: 0, bot_version: 10,
    moves: [{ option: "stay" }, { option: "vote:5" }],
  };
  const table = await saveNew(db, id, game);
  return { id, cursor: table.events.length };
}

async function saveNew(db, id, game) {
  const table = await simulate(game);
  const tx = db.transaction("tables", "readwrite");
  const keys = await tx.store.index("created").getAllKeys();
  for (const key of keys.slice(0, Math.max(0, keys.length - 19))) await tx.store.delete(key);
  await tx.store.add({ id, created: Date.now(), game, table });
  await tx.done;
  return table;
}
