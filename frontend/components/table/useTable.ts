import { useCallback, useEffect, useState, useRef } from "react";
import { api, Entry, historyList, post, remember, Table, TableError } from "./model";
import { prepareShell, readSession, saveSession } from "./offline";
type Move = { revision: number; option: string; speech: string };
import { chime } from "./Shell";

// 每次命令只确认版本，事件与可操作选项以同一份服务端快照为准。
async function load(id: string): Promise<Table> {
  const res = await fetch(api + "/" + id + "/stream", {
    cache: "no-store",
    signal: AbortSignal.timeout(15000),
  });
  if (!res.ok)
    throw new TableError(
      res.status,
      res.status === 404 ? "当前浏览器找不到这场对局。" : "暂时无法同步牌桌，请重试。",
    );
  const data = (await res.text()).split("\n").find((line) => line.startsWith("data: "));
  if (!data) throw new Error("未收到牌桌数据，请重试。");
  return JSON.parse(data.slice(6));
}

export function useTable(id: string) {
  const [table, setTable] = useState<Table>();
  const [cursor, seek] = useState(1);
  const [review, setReview] = useState(false);
  const [running, setRunning] = useState(true);
  const [speed, setSpeed] = useState(1);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [dealing, setDealing] = useState(false);
  const [help, setHelp] = useState(false);
  const [offline, setOffline] = useState(false);
  const [pending, setPending] = useState(false);
  const savedKey = "moon.projection." + id;
  const moveKey = "moon.move." + id;
  const cursorKey = "moon.cursor." + id;
  const queued = useRef<Move | undefined>(undefined);
  const lock = useRef(false);
  const initialized = useRef(false);
  const sync = useCallback(
    async (move?: Move) => {
      if (lock.current) return;
      lock.current = true;
      setBusy(true);
      setError("");
      if (move) {
        queued.current = move;
        saveSession(moveKey, move);
      }
      const command = queued.current ?? readSession<Move>(moveKey);
      function clearCommand() {
        queued.current = undefined;
        saveSession(moveKey);
        setPending(false);
      }
      function show(next: Table) {
        if (!initialized.current) {
          if (next.human && next.revision === 0 && !readSession(cursorKey + ".dealt")) setDealing(true);
          setReview(!!next.winner && historyList().some((i) => i.id === id && i.result));
          const saved = Number(readSession(cursorKey)) || 1;
          seek(Math.max(1, Math.min(saved, next.events.length)));
          initialized.current = true;
        }
        setTable(next);
      }
      try {
        if (command) {
          // Exact replay covers both a lost request and a lost response. Never advance the revision locally.
          try {
            await post("/" + id + "/moves", command);
          } catch (e) {
            if (!(e instanceof TableError) || e.status >= 500) throw e;
            if (e.status === 429) {
              setPending(true);
              setError(e.message);
              return;
            }
            clearCommand();
            setError(e.message);
            setRunning(false);
          }
        }
        const next = await load(id);
        show(next);
        saveSession(savedKey, next);
        setOffline(false);
        if (command && next.revision > command.revision) {
          if (queued.current || readSession(moveKey)) {
            seek((c) => Math.min(c + 1, next.events.length));
            setRunning(true);
            if (command.option !== "next") chime(392);
          }
          saveSession("moon.draft." + id + "." + command.revision);
          clearCommand();
        }
      } catch (e) {
        if (e instanceof TableError && [401, 403, 404].includes(e.status)) {
          saveSession(savedKey);
          clearCommand();
          setTable(undefined);
          setOffline(false);
          setError(e.message);
          return;
        }
        const saved = readSession<Table>(savedKey);
        if (saved?.events?.length) show(saved);
        setPending(!!command);
        setRunning(false);
        setOffline(true);
        if (!saved) setError("暂时无法同步。请保持当前页面，连接恢复后再试。");
        else if (command && !readSession(moveKey)) setError("浏览器存储空间不足，请保持当前页面。");
      } finally {
        lock.current = false;
        setBusy(false);
      }
    },
    [id, cursorKey, savedKey, moveKey],
  );
  useEffect(() => {
    void prepareShell().catch(() => {});
    const onOnline = () => void sync();
    const onOffline = () => setOffline(true);
    onOnline();
    window.addEventListener("online", onOnline);
    window.addEventListener("offline", onOffline);
    return () => {
      window.removeEventListener("online", onOnline);
      window.removeEventListener("offline", onOffline);
      delete document.documentElement.dataset.offlineReady;
    };
  }, [sync]);
  useEffect(() => {
    if (!offline || busy || error || !navigator.onLine) return;
    const timer = setTimeout(() => void sync(), 8000);
    return () => clearTimeout(timer);
  }, [offline, sync, busy, error]);
  const event = table?.events[cursor - 1];
  const atTip = !!table && cursor === table.events.length;
  const finished = !!table?.winner && atTip;
  const prompt = atTip && table?.prompt?.kind !== "CONTINUE" ? table?.prompt : null;
  const send = useCallback(
    (option: string, speech = "") => {
      if (!table || busy || pending) return;
      void sync({ option, speech, revision: table.revision });
    },
    [sync, table, busy, pending],
  );
  useEffect(() => {
    if (!table || !event) return;
    saveSession("moon.cursor." + id, cursor);
    if (finished) {
      setReview(true);
      const item: Entry | undefined = historyList().find((x) => x.id === id);
      if (item && !item.result) remember({ ...item, result: table.winner === "wolf" ? "狼队胜" : "好人胜" });
    }
  }, [id, cursor, table, event, finished]);
  const step = useCallback(() => {
    if (!table || busy) return;
    if (!atTip) seek(cursor + 1);
    else if (table.prompt?.kind === "CONTINUE") void send("next");
  }, [atTip, busy, cursor, send, table]);
  useEffect(() => {
    if (!running || help || dealing || !event || busy || finished || error || prompt) return;
    // 快放也要让飞票动画落到目标。查验、出局等关键信息多留一点时间。
    let ms = Math.max(450, 1450 / speed);
    if (event.kind === "speech") ms = Math.max(1000, 2200 / speed, (event.text.length * 105) / speed);
    if (event.kind === "vote") ms = Math.max(400, 720 / speed);
    if (["check", "death", "reveal", "badge"].includes(event.kind)) ms = Math.max(850, 2200 / speed);
    const timer = setTimeout(step, ms);
    return () => clearTimeout(timer);
  }, [running, help, dealing, event, busy, finished, error, prompt, step, speed]);
  function accept() {
    saveSession("moon.cursor." + id + ".dealt", 1);
    setDealing(false);
  }
  useEffect(() => {
    if (!event || dealing) return;
    if (event.kind === "night" || event.kind === "day" || event.kind === "end")
      chime(event.kind === "night" ? 174 : 349);
    else if (event.kind === "vote") chime(246);
  }, [event, dealing]);
  return {
    review,
    dealing,
    accept,
    table,
    cursor,
    seek,
    event,
    atTip,
    finished,
    prompt,
    running,
    setRunning,
    speed,
    setSpeed,
    send,
    busy: busy || pending,
    offline,
    pending,
    error,
    step,
    setHelp,
    sync: () => void sync(),
  };
}
