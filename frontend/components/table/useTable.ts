import { useCallback, useEffect, useState } from "react";
import { api, Entry, historyList, post, remember, Table } from "./model";
import { chime } from "./Shell";

// 每次命令只确认版本，事件与可操作选项以同一份服务端快照为准。
async function load(id: string): Promise<Table> {
  const res = await fetch(api + "/" + id + "/stream", {
    cache: "no-store",
    signal: AbortSignal.timeout(15000),
  });
  if (!res.ok)
    throw new Error(res.status === 404 ? "当前浏览器找不到这场对局。" : "暂时无法同步牌桌，请重试。");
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
  const reload = useCallback(
    async (initial = false) => {
      const next = await load(id);
      const key = "moon.cursor." + id;
      if (initial) {
        if (next.human && next.revision === 0 && !sessionStorage.getItem(key + ".dealt")) setDealing(true);
        setReview(!!next.winner && historyList().some((item) => item.id === id && item.result));
        const saved = Number(sessionStorage.getItem(key)) || 1;
        seek(Math.max(1, Math.min(saved, next.events.length)));
      }
      setTable(next);
      setError("");
      return next;
    },
    [id],
  );
  useEffect(() => {
    let active = true;
    void reload(true).catch((e) => {
      if (active) setError(e.message);
    });
    return () => {
      active = false;
    };
  }, [reload]);
  const event = table?.events[cursor - 1];
  const atTip = !!table && cursor === table.events.length;
  const finished = !!table?.winner && atTip;
  const prompt = atTip && table?.prompt?.kind !== "CONTINUE" ? table?.prompt : null;
  const send = useCallback(
    async (option: string, speech = "") => {
      if (!table || busy) return;
      setBusy(true);
      setError("");
      try {
        await post("/" + id + "/moves", { revision: table.revision, option, speech });
        const next = await reload();
        seek(Math.min(table.events.length + 1, next.events.length));
        if (option !== "next") {
          setRunning(true);
          chime(392);
        }
      } catch (e) {
        setRunning(false);
        setError(e instanceof Error ? e.message : "提交失败，请同步后再试。");
      } finally {
        setBusy(false);
      }
    },
    [id, table, busy, reload],
  );
  useEffect(() => {
    if (!table || !event) return;
    sessionStorage.setItem("moon.cursor." + id, String(cursor));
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
    sessionStorage.setItem("moon.cursor." + id + ".dealt", "1");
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
    busy,
    error,
    step,
    setHelp,
    sync: () => reload(!table).catch((e) => setError(e.message)),
  };
}
