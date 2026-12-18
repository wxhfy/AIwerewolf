import { browserOnly, load, post } from "@/components/table/transport";
import { getViewer } from "@/lib/viewer";
import { usePlayback } from "./usePlayback";
import { useCallback, useEffect, useState, useRef } from "react";
import { Entry, historyList, remember, Table, TableError } from "./model";
import { prepareShell, readSession, saveSession } from "./offline";
type Move = { revision: number; option: string; speech: string };
import { chime } from "./Shell";

export function useTable(id: string) {
  const [table, setTable] = useState<Table>();
  const [review, setReview] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [dealing, setDealing] = useState(false);
  const [offline, setOffline] = useState(false);
  const [pending, setPending] = useState(false);
  const savedKey = "moon.projection." + id;
  const moveKey = "moon.move." + id;
  const retryKey = moveKey + ".retry";
  const [retryAt, setRetryAt] = useState(0);
  const retryUntil = useRef(0);
  const retried = useRef(false);
  const cursorKey = "moon.cursor." + id;
  const queued = useRef<Move | undefined>(undefined);
  const lock = useRef(false);
  const initialized = useRef(false);
  const sync = useCallback(
    async (move?: Move) => {
      if (lock.current || retryUntil.current > Date.now()) return;
      lock.current = true;
      setBusy(true);
      setError("");
      if (move) {
        retried.current = false;
        queued.current = move;
        saveSession(moveKey, move);
      }
      const command = queued.current ?? readSession<Move>(moveKey);
      function clearCommand() {
        queued.current = undefined;
        saveSession(moveKey);
        saveSession(retryKey);
        setRetryAt(0);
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
        if (!initialized.current) await getViewer();
        if (command) {
          const due = readSession<number>(retryKey);
          if (due && due > Date.now()) {
            retryUntil.current = due;
            setRetryAt(due);
            setPending(true);
            const saved = readSession<Table>(savedKey);
            if (saved) show(saved);
            return;
          }
          if (due) retried.current = true;
          // Exact replay covers both a lost request and a lost response. Never advance the revision locally.
          try {
            await post("/" + id + "/moves", command);
          } catch (e) {
            if (!(e instanceof TableError) || e.status >= 500) throw e;
            if (e.status === 429) {
              setPending(true);
              const saved = readSession<Table>(savedKey);
              if (saved) show(saved);
              if (!retried.current && e.retrySeconds && e.retrySeconds <= 120) {
                const nextAttempt = Date.now() + e.retrySeconds * 1000;
                retried.current = true;
                saveSession(retryKey, nextAttempt);
                retryUntil.current = nextAttempt;
                setRetryAt(nextAttempt);
              } else {
                setError(e.message);
                setRetryAt(0);
              }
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
          const draft = "moon.draft." + id + ".";
          if (
            command.option.startsWith("ask:") &&
            next.revision === command.revision + 1 &&
            next.events.at(-1)?.kind === "speech" &&
            command.option === "ask:" + next.events.at(-1)?.actor
          ) {
            const original = readSession<string>(draft + command.revision);
            if (original) saveSession(draft + next.revision, original);
          }
          saveSession(draft + command.revision);
          saveSession(draft + command.revision + ".to");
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
        setOffline(!browserOnly);
        if (browserOnly) setError(e instanceof Error ? e.message : "存档暂时不可用，请重试。");
        else if (!saved) setError("暂时无法同步。请保持当前页面，连接恢复后再试。");
        else if (command && !readSession(moveKey)) setError("浏览器存储空间不足，请保持当前页面。");
      } finally {
        lock.current = false;
        setBusy(false);
      }
    },
    [id, cursorKey, savedKey, moveKey, retryKey],
  );
  useEffect(() => {
    if (!retryAt) return;
    const timer = setTimeout(
      () => {
        setRetryAt(0);
        retryUntil.current = 0;
        if (navigator.onLine) void sync();
      },
      Math.max(0, retryAt - Date.now()),
    );
    return () => clearTimeout(timer);
  }, [retryAt, sync]);
  const loaded = !!table;
  useEffect(() => {
    if (loaded && !browserOnly) void prepareShell().catch(() => {});
  }, [loaded, id]);
  useEffect(() => {
    const onOnline = () => void sync();
    const onOffline = () => setOffline(true);
    onOnline();
    if (browserOnly) return;
    window.addEventListener("online", onOnline);
    window.addEventListener("offline", onOffline);
    return () => {
      window.removeEventListener("online", onOnline);
      window.removeEventListener("offline", onOffline);
      delete document.documentElement.dataset.offlineReady;
    };
  }, [sync]);
  useEffect(() => {
    if (browserOnly || !offline || busy || retryAt || error || !navigator.onLine) return;
    const timer = setTimeout(() => void sync(), 8000);
    return () => clearTimeout(timer);
  }, [offline, sync, busy, error, retryAt]);
  const send = useCallback(
    (option: string, speech = "") => {
      if (!table || busy || pending) return;
      void sync({ option, speech, revision: table.revision });
    },
    [sync, table, busy, pending],
  );
  const advance = useCallback(() => send("next"), [send]);
  const playback = usePlayback(id, table, busy || pending || dealing || !!error, advance);
  const { seek, setRunning, finished } = playback;
  useEffect(() => {
    if (finished && table) {
      setReview(true);
      const item: Entry | undefined = historyList().find((x) => x.id === id);
      if (item && !item.result) remember({ ...item, result: table.winner === "wolf" ? "狼队胜" : "好人胜" });
    }
  }, [id, table, finished]);
  function accept() {
    saveSession("moon.cursor." + id + ".dealt", 1);
    setDealing(false);
  }
  return {
    ...playback,
    review,
    dealing,
    accept,
    table,
    send,
    busy: busy || pending,
    offline,
    pending,
    retryAt,
    error,
    sync: () => void sync(),
  };
}
