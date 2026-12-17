"use client";

import { useEffect, useRef, useState } from "react";
import { enterRoom } from "@/lib/viewer";
import { apiUrl } from "@/lib/api";
import { pauseRoom, resumeRoom } from "@/lib/gameApi";
import { historyList, remember, Table, TableError } from "@/components/table/model";
import { prepareShell, readSession, saveSession } from "@/components/table/offline";
import { usePlayback } from "@/components/table/usePlayback";

type Frame = Table & { id: string; seq: number; event_count: number };
type Status = { status: string; paused: boolean };
const projection = "?show_private=true&table=true";

async function read<T>(url: string, signal: AbortSignal, method = "GET"): Promise<T> {
  const res = await fetch(apiUrl(url), {
    method,
    cache: "no-store",
    signal: AbortSignal.any([signal, AbortSignal.timeout(15000)]),
  });
  if (!res.ok) throw new TableError(res.status, "无法读取房间");
  return res.json();
}

export function useRoomStream(roomId: string) {
  const [table, setTable] = useState<Frame>();
  const [generation, refresh] = useState(0);
  const [error, setError] = useState("");
  const [offline, setOffline] = useState(false);
  const [notice, setNotice] = useState("");
  const [paused, setPaused] = useState(false);
  const [changing, setChanging] = useState(false);
  const initialized = useRef(false);
  const id = "room." + roomId;
  const playback = usePlayback(id, table, false);
  const { seek } = playback;
  const sync = () => refresh((n) => n + 1);

  const loaded = !!table;
  useEffect(() => {
    if (loaded) void prepareShell().catch(() => {});
  }, [loaded, id]);
  useEffect(() => {
    const lost = () => setOffline(true);
    window.addEventListener("online", sync);
    window.addEventListener("offline", lost);
    return () => {
      window.removeEventListener("online", sync);
      window.removeEventListener("offline", lost);
      delete document.documentElement.dataset.offlineReady;
    };
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    const { signal } = controller;
    let source: EventSource | undefined;
    let timer: ReturnType<typeof setTimeout>;
    let slow: ReturnType<typeof setTimeout>;
    let cursor = -1;
    let retries = 0;
    const path = "/api/rooms/" + encodeURIComponent(roomId);
    const key = "moon.projection." + id;
    const stop = () => {
      source?.close();
      clearTimeout(timer);
      clearTimeout(slow);
    };
    function failed() {
      stop();
      setNotice("");
      setError("对局已停止，已保留最后收到的记录。");
    }
    function show(frame: Frame, cached = false) {
      if (signal.aborted || frame.seq <= cursor) return;
      cursor = frame.seq;
      if (!initialized.current) {
        initialized.current = true;
        const saved = readSession<number>("moon.cursor." + id);
        const end = frame.events.length;
        seek(Math.max(1, Math.min(end, saved || (frame.winner ? end : 1))));
      }
      if (!cached) {
        setOffline(false);
        saveSession(key, frame);
        const previous = historyList().find((item) => item.id === frame.id);
        if (!previous || (frame.winner && !previous.result))
          remember({
            id: frame.id,
            roomId,
            mode: "watch",
            count: frame.players.length,
            date: previous?.date || Date.now(),
            result: frame.winner ? (frame.winner === "wolf" ? "狼队胜" : "好人胜") : undefined,
          });
      }
      setTable(frame);
    }
    function waitForTurn() {
      clearTimeout(slow);
      slow = setTimeout(() => setNotice("正在等待模型行动，牌局进度已保留。"), 25000);
    }
    function subscribe(match: string, incremental = true) {
      if (signal.aborted) return;
      const query = new URLSearchParams({
        after_seq: String(Math.max(0, cursor)),
        moderator: "true",
        table: "true",
      });
      if (incremental) query.set("delta", "true");
      let previous: Frame | undefined;
      const stream = new EventSource(apiUrl(`/api/matches/${match}/stream?${query}`));
      source = stream;
      const current = () => !signal.aborted && source === stream;
      stream.onopen = () => {
        if (!current()) return;
        setOffline(false);
        setNotice("");
        waitForTurn();
      };
      const receive = (event: MessageEvent<string>) => {
        if (!current()) return;
        try {
          const wire: Frame & { base_seq?: number } = JSON.parse(event.data);
          const { base_seq: base, ...frame } = wire;
          if (
            frame.id !== match ||
            !Number.isSafeInteger(frame.seq) ||
            frame.seq !== Number(event.lastEventId) ||
            !Array.isArray(frame.events)
          )
            throw Error();
          if (frame.seq <= cursor) return;
          if (event.type === "delta") {
            if (!previous || base !== cursor || previous.seq !== base || frame.seq !== base + 1)
              throw Error();
            const prefix = previous.events;
            if (frame.events.some((turn, i) => turn.seq !== prefix.length + i + 1)) throw Error();
            frame.events = frame.events.length ? prefix.concat(frame.events) : prefix;
          }
          show(frame);
          previous = frame;
          retries = 0;
          setNotice("");
          waitForTurn();
        } catch {
          stop();
          if (incremental) {
            // Resume from the last applied frame. Never append across a gap or a new connection.
            subscribe(match, false);
            return;
          }
          setError("未能读取最新一步，请重新同步。");
        }
      };
      stream.addEventListener("snapshot", receive);
      stream.addEventListener("delta", receive);
      stream.addEventListener("complete", (event) => {
        if (!current()) return;
        stop();
        setNotice("");
        try {
          const end = JSON.parse(event.data);
          if (end.match_id === match && end.seq === cursor) return;
        } catch {
          // An invalid terminal cursor cannot confirm the last applied frame.
        }
        if (incremental) subscribe(match, false);
        else setError("终局记录不完整，请重新同步。");
      });
      stream.addEventListener("failed", () => {
        if (current()) failed();
      });
      stream.onerror = () => {
        if (!current()) return;
        stop();
        setNotice("正在从上一步续接…");
        if (++retries > 5) {
          setNotice("");
          setError("连接中断，可以回看已收到的内容。");
          return;
        }
        timer = setTimeout(() => subscribe(match, incremental), Math.min(15000, 1000 * 2 ** (retries - 1)));
      };
    }
    async function connect() {
      if (signal.aborted) return;
      let starting = false;
      try {
        setError("");
        setNotice("");
        await enterRoom(roomId);
        if (signal.aborted) return;
        const state = await read<Status>(path + "/control-status", signal);
        if (signal.aborted) return;
        setPaused(state.paused);
        const started = ["running", "queued", "paused", "completed", "finished", "failed"].includes(
          state.status,
        );
        starting = !started;
        const frame = started
          ? await read<Frame>(path + "/snapshot" + projection, signal)
          : (await read<{ snapshot: Frame }>(path + "/start" + projection, signal, "POST")).snapshot;
        if (signal.aborted) return;
        // A completed room can reconnect at exactly the cached sequence.
        // Confirm connectivity even when there is no new frame or SSE stream.
        setOffline(false);
        retries = 0;
        show(frame);
        if (state.status === "failed") return failed();
        if (!frame.winner) subscribe(frame.id);
      } catch (e) {
        if (signal.aborted) return;
        if (e instanceof TableError && [401, 403, 404].includes(e.status)) {
          saveSession(key);
          setTable(undefined);
          setError("当前访客找不到这场对局。请用开局时的浏览器打开，或回村新开一局。");
          return;
        }
        const saved = readSession<Frame>(key);
        if (saved) show(saved, true);
        setOffline(true);
        // The browser may report online before the room API is reachable.
        // Retry reads only. Never replay a start command in this loop.
        if (saved && !starting && navigator.onLine && retries < 3) {
          timer = setTimeout(() => void connect(), 1000 * 2 ** retries++);
        }
        if (!saved) setError("暂时无法连接房间，请稍后再试。");
      }
    }
    void connect();
    return () => {
      controller.abort();
      stop();
    };
  }, [generation, id, roomId, seek]);

  async function toggleRoom() {
    if (changing || offline) return;
    setChanging(true);
    try {
      const result = await (paused ? resumeRoom : pauseRoom)(roomId);
      setPaused(result.paused);
      setNotice("");
      if (!result.paused) sync();
    } catch {
      setError("未能确认房间状态，请重新同步。");
    } finally {
      setChanging(false);
    }
  }

  return {
    ...playback,
    table,
    review: !!table?.winner,
    offline,
    error,
    sync,
    room: { roomId, match: table?.id, eventCount: table?.event_count, paused, changing, toggleRoom, notice },
  };
}
