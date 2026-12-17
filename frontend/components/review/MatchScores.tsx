"use client";

import { useReviewStatus } from "@/hooks/useReviewStatus";

export function MatchScores({ matchId, offline }: { matchId: string; offline: boolean }) {
  const review = useReviewStatus(matchId, { enabled: !offline });
  const { status, analysis, error } = review;
  const rows = status.playerScores ?? [];
  const note = offline
    ? "联网后可读取本局评分。"
    : rows.length
      ? analysis?.learning_block_reason === "simulated_model"
        ? "模拟局 · 评分仅供演练。"
        : status.publishAllowed === false
          ? "本局未通过质量检查，评分仅供参考。"
          : "按座位排列 · 分数取自本局复盘"
      : error === "failed"
        ? "赛后分析未能生成评分。"
        : error
          ? error === "waiting" ? "自动刷新已暂停，点击重新读取查看进度。" : "暂时无法读取评分。"
          : status.status === "ready"
            ? "这份复盘没有可展示的席位评分。"
            : "正在整理决策与席位评分，完成后自动显示。";

  return (
    <section className="matchScores" aria-label="终局评分">
      <header>
        <h2>终局评分</h2>
        <p role="status">
          <span>{note}</span>
          {!!rows.length && !offline && <span> · 评分版本 {status.scoreVersion || "未标注"}</span>}
        </p>
        {!offline && error && (
          <button type="button" className="lineBtn" onClick={review.refresh}>重新读取</button>
        )}
      </header>
      {!offline && !!rows.length && (
        <ol>
          {rows.map(({ seat, name, score }) => (
            <li key={seat} data-testid={"seat-score-" + seat}>
              <span><b>玩家 {seat}</b> {name}</span>
              <strong>{score.toFixed(1)} <small>分</small></strong>
            </li>
          ))}
        </ol>
      )}
    </section>
  );
}
