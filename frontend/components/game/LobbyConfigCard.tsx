"use client";

import Link from "next/link";
import { Language } from "@/types";
import { t } from "@/lib/i18n";

interface LobbyConfigCardProps {
  language: Language;
  playerCount: number;
  model: string;
  simulation: boolean;
  localPreview: boolean | "loading" | "error";
  retry: () => void;
  isCreating: boolean;
  error: string;
  onPlayerCountChange: (value: number) => void;
  onCreateRoom: () => void;
}

export function LobbyConfigCard(props: LobbyConfigCardProps) {
  const { language, playerCount, model, isCreating, error, onPlayerCountChange, onCreateRoom } = props;
  const zh = language === Language.ZH;
  return (
    <section className="arenaSetup">
      <h1>{zh ? "模型房" : "Model Room"}</h1>
      <p>
        {props.simulation
          ? zh
            ? "演练模式 · 由本地程序扮演所有角色。"
            : "Exercise mode · All seats use a local simulation."
          : zh
            ? "旁观一局由大模型扮演所有角色的狼人杀。"
            : "Watch language models play every seat."}
      </p>
      {props.localPreview === "loading" ? (
        <p role="status">{zh ? "正在确认开局方式…" : "Checking availability…"}</p>
      ) : props.localPreview === "error" ? (
        <div>
          <p role="alert">{zh ? "暂时连不上模型房。" : "Model room unavailable."}</p>
          <button className="goldBtn" onClick={props.retry}>
            {zh ? "重试" : "Retry"}
          </button>
        </div>
      ) : props.localPreview ? (
        <div className="previewGuide">
          <h2>{zh ? "先看一局" : "Watch a replay"}</h2>
          <p>
            {zh
              ? "这里可以回看模型对局。要让千问现场开局，请双击「启动千问单局」，在终端输入密钥。"
              : "Replay a match here. Run the local Qwen launcher to start a live game."}
          </p>
          <Link className="goldBtn" href="/demo/replay">
            {zh ? "七人局选段" : "Replay"}
          </Link>
          <Link className="lineBtn" href="/">
            {zh ? "回村入座" : "Play"}
          </Link>
        </div>
      ) : (
        <>
          <dl>
            <dt>{zh ? "出场模型" : "Model"}</dt>
            <dd>{model || (zh ? "服务端默认" : "Server default")}</dd>
            <dt>{t("playerCount", language)}</dt>
            <dd className="boards">
              {[7, 8, 9, 10, 11, 12].map((count) => (
                <button
                  key={count}
                  disabled={isCreating}
                  onClick={() => onPlayerCountChange(count)}
                  aria-pressed={playerCount === count}
                >
                  {count}
                </button>
              ))}
            </dd>
          </dl>
          {playerCount === 7 && (
            <p role="status">
              {zh
                ? "本桌仅有一名普通村民，首夜出局就会分出胜负。想看多轮辩论，建议选 9 人。"
                : "The lone Villager can be eliminated on the first night, ending the game. Try 9 seats for more debate."}
            </p>
          )}
          <p>
            {props.simulation
              ? zh
                ? "可以完整体验开局、观战和复盘。本桌不调用外部模型，发言仅供演示。"
                : "Watch and review a complete game. No external model calls."
              : zh
                ? "开局前请确认模型服务与对局进程已就绪。模型调用可能产生费用。"
                : "Check the provider and match worker before starting. Model usage may incur charges."}
          </p>
          {error && (
            <p role="alert" className="error">
              {error}
            </p>
          )}
          <button className="goldBtn" onClick={onCreateRoom} disabled={isCreating}>
            {isCreating ? t("creating", language) : zh ? "开始 AI 对局" : "Start AI Match"}
          </button>
          <Link className="lineBtn" href="/demo/replay">
            {zh ? "回看选段" : "Replay"}
          </Link>
        </>
      )}
    </section>
  );
}
