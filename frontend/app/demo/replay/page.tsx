"use client";

import { useEffect, useState, type CSSProperties } from "react";
import { demoReplay as record } from "@/lib/demoReplayData";
import Shell from "@/components/table/Shell";
import Speech from "@/components/table/Speech";
import { cue } from "@/components/table/sound";
import Portrait from "@/components/table/Portrait";
import { Scene } from "@/components/table/Scene";
import { roles, Role } from "@/components/table/model";
import "@/components/table/table.css";
import "./sample.css";

const { steps, players, result, metrics, chapters } = record;
const player = (id?: string) => players.find((p) => p.id === id);
const night = (i: number) => steps[i]?.phaseLabel.startsWith("夜晚");

// This historical excerpt only has selected decisions. It cannot reconstruct a full model table or its ballot counts.
export default function FixedReplayDemoPage() {
  const [{ index, previous }, move] = useState({ index: 0, previous: -1 });
  function seek(target: number) {
    move((current) => ({ index: target, previous: current.index }));
  }
  const [running, play] = useState(true);
  const [help, showHelp] = useState(false);
  const [speed, setSpeed] = useState(1);
  const done = index === steps.length;
  const step = steps[Math.min(index, steps.length - 1)];
  const actor = player(step.actorId)!;
  const target = player(step.targetId);
  const dark = !done && night(index);
  const activeChapter = chapters.findLast((chapter) => chapter.stepIndex <= index);
  // Chapter buttons can skip over the first action of a new day.
  const change = previous < 0 || previous === steps.length || night(previous) !== dark;
  const kind = done ? "end" : dark ? "night" : "day";
  const sound = change || done ? kind : step.kind;
  useEffect(() => {
    cue(sound);
  }, [sound, index]);
  useEffect(() => {
    if (!running || done || help) return;
    const timeout = setTimeout(
      () => seek(index + 1),
      (Math.max(3300, step.text.length * 115) + (change ? 2350 : 0)) / speed,
    );
    return () => clearTimeout(timeout);
  }, [index, done, running, change, help, speed, step]);
  function jump(i: number) {
    seek(i);
    play(false);
  }
  return (
    <Shell table model excerpt onHelp={showHelp}>
      {(change || done) && (
        <Scene
          key={index}
          speed={speed}
          result={result.winnerLabel}
          turn={{
            kind,
            day: step.day,
            seq: index,
            actor: null,
            target: null,
            phase: step.phaseLabel,
            text: "",
            private: false,
          }}
        />
      )}
      <main className={"wrap playLayout excerpt " + (dark ? "byNight" : "byDay")}>
        <div className="playGrid">
          <div className="stage">
            <section className="panorama">
              <div className="landscape" aria-hidden="true" />
              <div className="mistRibbon" aria-hidden="true" />
              <div className="announcement speechText" key={index}>
                <div className="phaseChip">
                  第 {step.day} {dark ? "夜" : "天"}<span>{done ? "终局" : step.phaseLabel}</span>
                </div>
                <h1 className="announcer">{done ? result.winnerLabel : actor.seat + " 号 " + actor.name}</h1>
                {!done && step.kind === "talk" ? (
                  <Speech text={step.text} animate={running && speed === 1} />
                ) : (
                  <p aria-live="polite">{done ? "全局 MVP " + result.mvp : step.text}</p>
                )}
              </div>
            </section>
            <div className="gameBar">
              <div className="gameInfo">
                <strong>历史选段</strong>
                <span>上帝视角</span>
              </div>
              {done
                ? "共 " + steps.length + " 步"
                : step.kindLabel + (target ? " · " + target.seat + " 号 " + target.name : "")}
            </div>
            <div className="seats" style={{ "--seats": 7, "--mobile-seats": 4 } as CSSProperties}>
              {players.map((p) => (
                <div
                  className={
                    "seat " +
                    (p.camp === "wolf" ? "red " : "") +
                    (done
                      ? p.aliveAtEnd
                        ? ""
                        : "gone"
                      : p === actor
                        ? "acting"
                        : p === target
                          ? "receiving"
                          : "")
                  }
                  key={p.id}
                >
                  <span className="avatar">
                    <Portrait persona={p.name} />
                    <b>0{p.seat}</b>
                  </span>
                  <span className="seatCaption">
                    <strong>{p.name}</strong>
                    <small>
                      {roles[p.role as Role][0]}
                      {done && (
                        <span className="excerptScore">
                          玩家 {p.seat}
                          <span className="scoreSeparator"> · </span>
                          <span>{p.finalScore.toFixed(1)} 分</span>
                        </span>
                      )}
                    </small>
                  </span>
                </div>
              ))}
            </div>
            <div className="commandPanel">
              <div className="controls">
                <button disabled={!index} onClick={() => jump(index - 1)}>
                  上一步
                </button>
                <button
                  onClick={() => {
                    if (done) seek(0);
                    play(done || !running);
                  }}
                >
                  {done ? "从头看" : running ? "暂停" : "播放"}
                </button>
                <button disabled={done} onClick={() => jump(index + 1)}>
                  下一步
                </button>
                <button onClick={() => setSpeed(speed === 1 ? 2 : 1)}>{speed}×</button>
                <span className="progress">
                  <i style={{ width: (Math.min(index + 1, steps.length) / steps.length) * 100 + "%" }} />
                </span>
                <small>
                  {Math.min(index + 1, steps.length)} / {steps.length}
                </small>
              </div>
            </div>
            <div className="chapters">
              {chapters.map((c) => (
                <button
                  key={c.label}
                  onClick={() => jump(c.stepIndex)}
                  aria-current={!done && activeChapter === c ? "step" : undefined}
                >
                  {c.label}
                </button>
              ))}
              <button aria-current={done ? "step" : undefined} onClick={() => jump(steps.length)}>终局</button>
            </div>
          </div>
          <aside>
            <h2>七人局 · 摘录</h2>
            <p>
              {record.source.finishedAt} · 共 {metrics.decisions} 次决策，选录 {steps.length}{" "}
              步。这里保留模型当时的说法，实际动作以原始事件为准。
            </p>
            <h2>关键转折</h2>
            {chapters.map((c) => (
              <button key={c.label} onClick={() => jump(c.stepIndex)}>
                <b>{c.label}</b>
                {index >= c.stepIndex && c.note}
              </button>
            ))}
            <h2>当时的评估</h2>
            <p>
              其中 {metrics.retrievalHits} 次检索到策略，平均每步用时{" "}
              {(metrics.avgLatencyMs / 1000).toFixed(1)} 秒。
              {done
                ? "小像下方为终局评分。"
                : "当前步骤耗时 " +
                  (step.latencyMs / 1000).toFixed(1) +
                  " 秒，" +
                  (step.retrievalUsed ? "有" : "无") +
                  "策略参考。"}
            </p>
            <details>
              <summary>运行记录</summary>
              <p>
                {record.source.model} · {metrics.totalTokens.toLocaleString("zh-CN")} tokens
              </p>
              {steps.map((s, i) => (
                <button key={s.id} onClick={() => jump(i)}>
                  {i + 1} {player(s.actorId)?.name} {s.kindLabel} · {s.tokenTotal} tokens
                </button>
              ))}
            </details>
          </aside>
        </div>
      </main>
    </Shell>
  );
}
