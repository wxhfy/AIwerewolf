import { useCallback, useEffect, useRef, useState } from "react";
import { Table } from "./model";
import { saveSession } from "./offline";
import { cue } from "./sound";

export function usePlayback(id: string, table: Table | undefined, blocked: boolean, advance?: () => void) {
  const [cursor, seek] = useState(1);
  const [running, setRunning] = useState(true);
  const [speed, setSpeed] = useState(1);
  const [help, setHelp] = useState(false);
  const event = table?.events[cursor - 1];
  const atTip = !!table && cursor === table.events.length;
  const finished = !!table?.winner && atTip;
  const prompt = atTip && table?.prompt?.kind !== "CONTINUE" ? table?.prompt : null;
  const canAdvance = atTip && table?.prompt?.kind === "CONTINUE" ? advance : undefined;
  const step = useCallback(() => {
    if (blocked) return;
    if (!atTip) seek(cursor + 1);
    else canAdvance?.();
  }, [atTip, blocked, cursor, canAdvance]);

  // SSE snapshots can repeat the current turn. Do not restart the reading clock on every update.
  const kind = event?.kind;
  const length = event?.text.length || 0;
  useEffect(() => {
    if (!running || help || blocked || !kind || finished || prompt || (atTip && !canAdvance)) return;
    let ms = Math.max(450, 1450 / speed);
    if (kind === "night" || kind === "day") ms = Math.max(ms, 2650 / Math.min(speed, 2));
    if (kind === "speech" || kind === "whisper") ms = Math.max(1000, 2200 / speed, (length * 105) / speed);
    if (kind === "vote") ms = Math.max(400, 720 / speed);
    if (["check", "death", "reveal", "badge"].includes(kind)) ms = Math.max(850, 2200 / speed);
    const timer = setTimeout(step, ms);
    return () => clearTimeout(timer);
  }, [running, help, blocked, kind, length, atTip, canAdvance, finished, prompt, step, speed]);

  useEffect(() => {
    if (kind) saveSession("moon.cursor." + id, cursor);
  }, [kind, cursor, id]);
  // Reconnecting or unblocking the same event must not play a second cue.
  const lastCue = useRef("");
  const sound = prompt ? "prompt" : kind;
  useEffect(() => {
    const key = id + ":" + cursor + ":" + sound;
    if (!sound || blocked || lastCue.current === key) return;
    lastCue.current = key;
    if (speed === 1 || sound === "prompt" || sound === "end") cue(sound);
  }, [id, sound, cursor, blocked, speed]);
  return {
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
    step,
    setHelp,
  };
}
