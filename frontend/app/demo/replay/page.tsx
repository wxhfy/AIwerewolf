"use client";

import { useEffect, useState, type CSSProperties } from "react";
import { demoReplay as record } from "@/lib/demoReplayData";
import Shell from "@/components/table/Shell";
import Speech from "@/components/table/Speech";
import { cue } from "@/components/table/sound";
import Portrait from "@/components/table/Portrait";
import { Scene } from "@/components/table/Scene";
import { roles } from "@/components/table/model";
import "@/components/table/table.css";
import "./sample.css";

const { steps, players, result, metrics, chapters } = record;
const player = (seat?: number) => players.find((p) => p.seat === seat);
const night = (i: number) => steps[i]?.phaseLabel.startsWith("夜晚");

// A guess never changes the recorded shot or the outcome.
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
  const [guess, choose] = useState<number>();
  const actor = player(step.actor);
  const target = player(step.target);
  const question = step.kind === "prompt";
  const shot = !done && step.kind === "shot";
  const dark = !done && night(index);
  const activeChapter = chapters.findLast((chapter) => chapter.stepIndex <= index);
  // Chapter buttons can skip over the first action of a new day.
  const change = previous < 0 || previous === steps.length || night(previous) !== dark;
  const kind = done ? "end" : dark ? "night" : "day";
  const sound = change || done ? kind : shot ? "death" : step.kind;
  useEffect(() => {
    cue(sound);
  }, [sound, index]);
  useEffect(() => {
    if (!running || done || help || question) return;
    const timeout = setTimeout(
      () => seek(index + 1),
      (Math.max(3300, step.text.length * 115) + (change ? 2350 : 0)) / speed,
    );
    return () => clearTimeout(timeout);
  }, [index, done, running, change, help, speed, step, question]);
  function jump(i: number) {
    choose(undefined);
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
                  第 {step.day} {night(index) || done ? "夜" : "天"}<span>{done ? "终局" : step.phaseLabel}</span>
                </div>
                <h1 className="announcer">{done ? result.winnerLabel : actor ? actor.seat + " 号 " + actor.name : step.title}</h1>
                {!done && step.kind === "talk" ? (
                  <Speech text={step.text} animate={running && speed === 1} />
                ) : (
                  <p aria-live="polite">{done ? "全局 MVP " + result.mvp : step.text}</p>
                )}
              </div>
            </section>
            <div className="gameBar">
              <div className="gameInfo">
                <strong>警徽迷局</strong>
                <span>{done ? "全员亮牌" : question ? "猎人视角" : "公开视角"}</span>
              </div>
              {done
                ? "共 " + steps.length + " 步"
                : question ? "选人练习" : step.kind === "talk" ? "桌上原话" : "第 " + step.seq + " 条事件"}
            </div>
            <div className="seats" style={{ "--seats": 7, "--mobile-seats": 4 } as CSSProperties}>
              {players.map((p) => (
                <div
                  className={
                    "seat " +
                    (done && p.role === "Werewolf" ? "red " : "") +
                    (p.outAt && p.outAt <= step.seq ? "gone " : "") +
                    (done ? "" : p === actor ? "acting" : p === target ? "receiving" : "")
                  }
                  key={p.seat}
                >
                  <span className="avatar">
                    <Portrait persona={p.name} />
                    <b>0{p.seat}</b>
                  </span>
                  <span className="seatCaption">
                    <strong>{p.name}</strong>
                    <small>
                      {done ? roles[p.role][0] : p.outAt && p.outAt <= step.seq ? "已出局" : "身份未明"}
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
            {question && (
              <div className="lastShot" role="group" aria-label="替猎人选一枪">
                <p>从两次放逐和传徽找线索。选人后揭晓原局。</p>
                {players.filter(p => !p.outAt || p.outAt > step.seq).map(p => (
                  <button key={p.seat} onClick={() => {
                    choose(p.seat);
                    play(false);
                    seek(index + 1);
                  }}>{p.seat} 号 {p.name}</button>
                ))}
              </div>
            )}
            {shot && guess && (
              <p className="shotAnswer" role="status">
                {guess === target?.seat
                  ? "命中！你和原局猎人都选了 " + guess + " 号。"
                  : "你选了 " + guess + " 号。原局猎人选了 " + target?.seat + " 号。"}
                点「终局」揭晓身份。
              </p>
            )}
            <div className="commandPanel">
              <div className="controls">
                <button disabled={!index} onClick={() => jump(index - 1)}>
                  上一步
                </button>
                <button
                  disabled={question}
                  onClick={() => {
                    if (done) {
                      choose(undefined);
                      seek(0);
                    }
                    play(done || !running);
                  }}
                >
                  {done ? "从头看" : question ? "待选" : running ? "暂停" : "播放"}
                </button>
                <button disabled={done} onClick={() => jump(index + 1)}>
                  {question ? "看原局" : "下一步"}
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
            <p>{record.source.finishedAt} · 两次传徽，最后一枪。第三夜可以替猎人选人，也可以直接看原局。</p>
            <p>“桌上原话”保留当局公开发言，可能有记错或虚报。票向和出局以结算事件为准。</p>
            <h2>关键转折</h2>
            {chapters.map((c) => (
              <button key={c.label} onClick={() => jump(c.stepIndex)}>
                <b>{c.label}</b>
                {index >= c.stepIndex && c.note}
              </button>
            ))}
            {done && (
              <>
                <h2>终局复盘</h2>
                <p>5 号第二天投中 6 号，第三夜开枪带走 2 号。司南撕掉了警徽（#131），两名狼人全部出局，好人获胜（#133）。</p>
                <p>两名狼人连续两轮同票，第二任警长还把警徽交给了队友。这些是复盘线索，猎人没有公开解释开枪动机。</p>
                <p>分数按新版规则重算，竞选支持票不计入放逐命中。你的选择不改写历史评分。</p>
              </>
            )}
            <details>
              <summary>运行记录</summary>
              <p>{record.source.model} · 共 {metrics.decisions} 次决策，平均耗时 {(metrics.avgLatencyMs / 1000).toFixed(1)} 秒。</p>
              <p>{metrics.totalTokens.toLocaleString("zh-CN")} tokens · 评分版本 {record.source.scoreVersion}</p>
              {steps.slice(0, index + 1).map((s, i) => (
                <button key={s.seq} onClick={() => jump(i)}>
                  #{s.seq} · {s.phaseLabel} {player(s.actor)?.name}
                </button>
              ))}
            </details>
          </aside>
        </div>
      </main>
    </Shell>
  );
}
