"use client";

import { getViewer, Viewer } from "@/lib/viewer";
import { browserOnly } from "@/components/table/transport";
import Link from "next/link";
import { ReactNode, useEffect, useRef, useState } from "react";
import { Icon, Sigil } from "./Icon";
import { historyList, Role, roles, wolf } from "./model";
import "./moon.css";

let context: AudioContext | undefined;
export function chime(frequency = 440) {
  if (localStorage.getItem("moon.sound") !== "yes" || !window.AudioContext) return;
  context ??= new AudioContext();
  if (context.state === "suspended") void context.resume();
  const start = context.currentTime;
  [1, 1.5, 2].forEach((ratio, i) => {
    const oscillator = context!.createOscillator(),
      gain = context!.createGain();
    oscillator.frequency.value = frequency * ratio;
    const when = start + i * 0.055;
    gain.gain.setValueAtTime(0, when);
    gain.gain.linearRampToValueAtTime(0.045 / (i + 1), when + 0.024);
    gain.gain.exponentialRampToValueAtTime(0.0001, when + 1.6);
    oscillator.connect(gain).connect(context!.destination);
    oscillator.start(when);
    oscillator.stop(when + 1.65);
  });
}

export function Modal({ title, close, children }: { title: string; close: () => void; children: ReactNode }) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const dialog = ref.current!;
    dialog.showModal();
    return () => dialog.close();
  }, []);
  return (
    <dialog
      className="moonDialog"
      ref={ref}
      aria-label={title}
      onCancel={close}
      onClick={(e) => {
        if (e.target === ref.current) close();
      }}
    >
      <div className="modalPane">
        <div className="between">
          <h2>{title}</h2>
          <button aria-label="关闭" className="circleBtn" onClick={close}>
            <Icon name="close" />
          </button>
        </div>
        {children}
      </div>
    </dialog>
  );
}

function Guide({ model, excerpt }: { model: boolean; excerpt: boolean }) {
  return (
    <>
      <p className="hint">
        {excerpt
          ? "七人选段收录了一场历史对局中的部分决策。可暂停或跳到关键时刻。 "
          : model
            ? "模型房由服务端推进。播放键只控制本地回看，暂停对局才会让后台在行动间歇停下。"
            : "其他村民由本地程序扮演。试着说「我怀疑 3 号」，听听谁会接话。"}
        {!excerpt &&
          "「笔记」里能查到每个人说了什么、谁提到过他、票投给了谁。入座后可给身份未知的村民做标记。终局后，从笔记或票型可以回到当时的牌桌。"}
      </p>
      <div className="rules">
        <b>夜晚</b> 按身份行动。白天依次竞选警长、发言、投票放逐，警长一票抵 1.5
        票。平票进入加赛，再平票则无人出局。{!model && "快速桌放逐后公开阵营。"}
        <br />
        <b>好人</b> 淘汰所有狼人获胜。
        <br />
        <b>狼人</b> 人数追平好人，或淘汰全部神职或全部村民即获胜。
        {!excerpt && (model ? "模型房默认上限为 20 天，达到上限时狼队获胜。" : "快速桌上限为 10 天，达到上限时狼队获胜。")}
      </div>
      <div className="ruleList">
        {(Object.keys(roles) as Role[]).map((role) => (
          <div key={role} className={wolf(role) ? "red" : ""}>
            <Sigil name={roles[role][2]} />
            <div>
              <b>{roles[role][0]}</b>
              <p>
                {model && role === "Witch"
                  ? "解药和毒药各一瓶，留意同守同救。用药以本局规则为准。"
                  : roles[role][1]}
              </p>
            </div>
          </div>
        ))}
      </div>
    </>
  );
}

function History({ viewer }: { viewer?: Viewer }) {
  const list = historyList();
  return (
    <div className="records">
      {viewer && (
        <span className="readerRecord">
          当前{viewer.kind === "guest" ? "访客" : "玩家"} · {viewer.user_id.slice(-8)}
        </span>
      )}
      <p className="hint">
        {list.length ? "本浏览器最近 20 局 · 点击继续或回看" : "还没有对局，入座或观战后就能在这里找到记录。"}
      </p>
      {list.map((i) => (
        <Link href={i.roomId ? "/room/" + i.roomId + "/play?mode=ai" : "/table/" + i.id} key={i.id}>
          <Icon name={i.mode === "play" ? "swords" : "eye"} />
          <span>
            {i.count} 人 · {i.roomId ? "模型房" : i.mode === "play" ? "入座" : "观战"}
            <small>
              {new Date(i.date).toLocaleString("zh-CN", {
                month: "numeric",
                day: "numeric",
                hour: "2-digit",
                minute: "2-digit",
              })}
            </small>
          </span>
          <b>{i.result || "继续对局"}</b>
          <Icon name="arrows" size={16} />
        </Link>
      ))}
    </div>
  );
}

export default function Shell({
  children,
  table = false,
  model = false,
  excerpt = false,
  onHelp,
}: {
  children: ReactNode;
  table?: boolean;
  model?: boolean;
  excerpt?: boolean;
  onHelp?: (open: boolean) => void;
}) {
  const [overlay, setOverlay] = useState<"guide" | "history" | null>(null);
  const [sound, setSound] = useState(false);
  const [viewer, setViewer] = useState<Viewer>();
  useEffect(() => {
    if (!table)
      void getViewer()
        .then(setViewer)
        .catch(() => {});
  }, [table]);
  useEffect(() => {
    setSound(localStorage.getItem("moon.sound") === "yes");
  }, []);
  function toggleSound() {
    localStorage.setItem("moon.sound", sound ? "no" : "yes");
    setSound(!sound);
    chime(392);
  }
  return (
    <div className={table ? "moonApp atTable" : "moonApp"}>
      <div className="valley" aria-hidden="true">
        {!table && (
          <>
            <div className="mist" />
            <div className="flock">
              {Array.from({ length: 6 }, (_, i) => (
                <i key={i} />
              ))}
            </div>
          </>
        )}
      </div>
      <header className="moonHeader">
        <div className="wrap topRow">
          {table && (
            <Link href="/" className="navBack">
              <Icon name="back" size={20} />
              回村
            </Link>
          )}
          {viewer && !table && (
            <span className="readerId">
              {viewer.kind === "guest" ? "访客" : "玩家"} · {viewer.user_id.slice(-8)}
            </span>
          )}
          <nav>
            <button
              className="guideBtn"
              onClick={() => {
                setOverlay("guide");
                onHelp?.(true);
              }}
              aria-label="玩法说明"
            >
              <Icon name="book" size={19} />
              玩法说明
            </button>
            {!table && (
              <>
                <button onClick={() => setOverlay("history")}>
                  <Icon name="time" size={19} />
                  对局簿
                </button>
                <Link href={browserOnly ? "/demo/replay" : "/arena"}>
                  {browserOnly ? "七人选段" : "模型房"}
                </Link>
              </>
            )}
            <button
              className="circleBtn"
              onClick={toggleSound}
              title={sound ? "关闭音效" : "开启音效"}
              aria-label={sound ? "关闭音效" : "开启音效"}
            >
              <Icon name={sound ? "sound" : "quiet"} size={20} />
            </button>
          </nav>
        </div>
      </header>
      {children}
      {overlay && (
        <Modal
          title={overlay === "guide" ? "玩法说明" : "对局簿"}
          close={() => {
            setOverlay(null);
            onHelp?.(false);
          }}
        >
          {overlay === "guide" ? <Guide model={model} excerpt={excerpt} /> : <History viewer={viewer} />}
        </Modal>
      )}
    </div>
  );
}
