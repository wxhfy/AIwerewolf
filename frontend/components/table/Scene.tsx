"use client";

import { useEffect, useRef, type CSSProperties } from "react";
import type { Turn } from "./model";
import "./scene.css";

const durations = { night: 2350, day: 2180, end: 1850 };
export function Scene({ turn, result, speed }: { turn: Turn; result: string; speed: number }) {
  const dialog = useRef<HTMLDialogElement>(null);
  const kind = turn.kind as keyof typeof durations;
  const duration = durations[kind] / Math.min(2, speed);
  useEffect(() => {
    const reduce = window.matchMedia("(prefers-reduced-motion: reduce)");
    if (!duration || reduce.matches) return;
    const scene = dialog.current;
    if (!scene) return;
    const onPreference = () => {
      if (reduce.matches) scene.close();
    };
    reduce.addEventListener("change", onPreference);
    scene.showModal();
    const timer = window.setTimeout(() => scene.close(), duration);
    return () => {
      reduce.removeEventListener("change", onPreference);
      clearTimeout(timer);
      scene.close();
    };
  }, [duration]);

  const dark = kind === "night" || (kind === "end" && result.startsWith("狼人"));
  return (
    <dialog
      ref={dialog}
      aria-label="章节过场"
      className={"sceneChange " + (dark ? "dusk" : "sunrise")}
      data-phase={kind}
      style={{ "--duration": duration + "ms" } as CSSProperties}
    >
      <div className="sceneSky" />
      <div className="sceneMist" />
      <div className="scenePines" />
      <div className={dark ? "sceneLights" : "sceneBirds"} aria-hidden="true">
        {Array.from({ length: dark ? 20 : 6 }, (_, i) => (
          <i
            key={i}
            style={{
              left: (dark ? (i * 37) % 100 : (i * 23) % 94) + "%",
              top: (dark ? 48 + (i * 29) % 48 : (i * 37) % 86) + "%",
              animationDelay: -(i * 139) + "ms",
            }}
          />
        ))}
      </div>
      <div className="sceneType">
        <span>
          第 {turn.day} {kind === "night" || (kind === "end" && turn.phase.startsWith("夜晚")) ? "夜" : "天"}
          {kind === "end" ? "　终局" : ""}
        </span>
        <strong>{kind === "night" ? "夜幕降临" : kind === "day" ? "晨光初现" : result}</strong>
        <small>{kind === "night" ? "天黑请闭眼" : kind === "day" ? "天亮请睁眼" : "全员亮牌"}</small>
      </div>
      <button onClick={() => dialog.current?.close()}>跳过动画</button>
    </dialog>
  );
}
