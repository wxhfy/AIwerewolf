"use client";

import { Language } from "@/types";
import { t } from "@/lib/i18n";

interface LobbyConfigCardProps {
  language: Language;
  playerCount: number;
  model: string;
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
      <p>{zh ? "旁观一局由大模型扮演所有角色的狼人杀。" : "Watch language models play every seat."}</p>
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
      <p>
        {zh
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
    </section>
  );
}
