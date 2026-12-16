import type { MatchAnalysis } from "@/hooks/useReviewStatus";

export function AnalysisSummary({ data, zh }: { data: MatchAnalysis; zh: boolean }) {
  const { job, scoring_tiers: tiers, strategy_counts: strategy } = data;
  const debate = data.debate_quality;
  const quality = (score: number, turns: number) => turns > 0 ? score.toFixed(2) : "—";
  const phases = [
    ["DAY_BADGE_SPEECH", "警长竞选", "Election"],
    ["DAY_SPEECH", "白天讨论", "Debate"],
    ["DAY_PK_SPEECH", "平票加赛", "Tie-break"],
    ["DAY_SHERIFF_CLOSING", "警长归票", "Closing"],
  ].filter(([phase]) => (data.debate_phases?.[phase]?.speech_turns ?? 0) > 0);
  const count = data.evaluated_decision_count;
  const light = tiers.light_llm || 0;
  const heavy = tiers.heavy_llm || 0;
  const blocked = ["ineligible", "blocked"].includes(data.learning_status);
  const ready = job.status === "completed";
  const simulated = data.learning_block_reason === "simulated_model";
  const label = (cn: string, en: string) => (zh ? cn : en);
  const legacy = data.learning_status === "unknown";
  const versions = Object.entries(data.evaluator_versions ?? {});
  const policy = legacy
    ? label("旧局未核验", "Unverified legacy match")
    : blocked
      ? label("本局不参与学习", "Learning blocked")
      : job.status === "failed"
        ? label("分析已停止", "Analysis stopped")
        : ready
          ? label("已完成整理", "Processed")
          : job.retry_at
            ? label("等待重试", "Retry scheduled")
            : label("分析中", "Analyzing");
  return (
    <section className="border-y border-current/20 py-3 text-sm text-textPrimary" aria-live="polite">
      <div className="flex flex-wrap gap-x-8 gap-y-3">
        <div>
          <h2 className="font-semibold">
            {label("决策评分", "Scored decisions")} · {count} / {data.decision_count}
          </h2>
          <p className="mt-1 text-xs text-text-sub">
            {label("规则", "Rules")} {count - light - heavy} · {label("轻量评审", "Light")} {light} ·{" "}
            {label("深度评审", "Panel")} {heavy}
            {versions.length > 0 && (
              <span className="block">{versions.map(([key, n]) => key + " × " + n).join(" · ")}</span>
            )}
          </p>
        </div>
        <div>
          <h2 className="font-semibold">
            {label("经验整理", "Lessons")} · {policy}
          </h2>
          <p className="mt-1 text-xs text-text-sub">
            {simulated
              ? label("模拟对局仅供演练，后续对局不引用。", "Simulation only. Excluded from future matches.")
              : legacy
                ? label(
                    "缺少学习审核记录，后续对局不引用。",
                    "Missing learning approval. Excluded from future matches.",
                  )
                : blocked
                  ? label("保留复盘，后续对局不引用本局。", "Review retained. No recall in future matches.")
                  : ready
                    ? label(
                        `关联条目中，候选 ${strategy.candidate || 0} · 已启用 ${strategy.active || 0}`,
                        `Related records · ${strategy.candidate || 0} candidate · ${strategy.active || 0} active`,
                      )
                    : label(
                        `已尝试 ${job.attempts} / ${job.max_attempts} 次`,
                        `Attempts ${job.attempts} / ${job.max_attempts}`,
                      )}
          </p>
        </div>
        <div>
          <h2 className="font-semibold">{label("记录核对", "Decision audit")}</h2>
          <p className="mt-1 text-xs text-text-sub">
            {label("兜底", "Fallbacks")} {data.fallback_count} · {label("执行与落库不一致", "Trace gaps")}{" "}
            {data.trace_gaps}
          </p>
        </div>
        {debate && (debate.scored_turns > 0 || debate.challenge_skill_loads > 0 || phases.length > 0) && (
          <div className="min-w-0">
            <h2
              className="font-semibold"
              title={label(
                "按公开发言线索计算，满分为 1。分组均分只描述本局表现。",
                "Public speech signals, scored out of 1. Group averages describe this match only.",
              )}
            >
              {label("公开质问与回应", "Challenges and replies")} · {quality(debate.mean_score, debate.scored_turns)}
            </h2>
            <p className="mt-1 text-xs text-text-sub">
              {label("质问技巧加载", "Challenge skill loads")} {debate.challenge_skill_loads} ·{" "}
              {label("可评分发言", "Scored turns")} {debate.scored_turns}
            </p>
            {debate.scored_turns === 0 ? (
              <p className="mt-1 text-xs text-text-sub">
                {label("尚无可评分的点名质问或回应。", "No scorable targeted exchanges yet.")}
              </p>
            ) : (
              <>
                {debate.challenges > 0 && (
                  <p className="mt-1 text-xs text-text-sub">
                    {label("有据可查的质问", "Anchored questions")} {debate.anchored_challenges}/{debate.challenges} ·{" "}
                    {label("质问均分", "Challenge mean")} {quality(debate.mean_challenge_score, debate.challenges)}
                  </p>
                )}
                {debate.replies > 0 && (
                  <p className="mt-1 text-xs text-text-sub">
                    {label("直接回应", "Direct replies")} {debate.direct_replies}/{debate.replies} ·{" "}
                    {label("明确表态", "Stated positions")} {debate.updated_replies}/{debate.replies} ·{" "}
                    {label("回应均分", "Reply mean")} {quality(debate.mean_reply_score, debate.replies)}
                  </p>
                )}
                <p className="mt-1 text-xs text-text-sub">
                  {label("已加载技巧的发言均分", "Mean with skill")}{" "}
                  {quality(debate.skill_mean_score, debate.skill_scored_turns)} ·{" "}
                  {label("未加载", "Without skill")}{" "}
                  {quality(debate.other_dialogue_mean_score, debate.scored_turns - debate.skill_scored_turns)}
                </p>
              </>
            )}
          </div>
        )}
      </div>
      {phases.length > 0 && (
        <details className="mt-3 border-t border-current/10 pt-2 text-xs">
          <summary className="cursor-pointer py-1 font-semibold">
            {label("按阶段查看对质", "Review exchanges by phase")}
          </summary>
          <div className="overflow-x-auto">
            <table className="w-full text-right tabular-nums">
              <thead className="text-text-sub">
                <tr>
                  <th className="py-2 text-left" scope="col">{label("阶段", "Phase")}</th>
                  <th scope="col">{label("发言", "Turns")}</th>
                  <th scope="col">{label("加载", "Loads")}</th>
                  <th scope="col">{label("质问", "Questions")}</th>
                  <th scope="col">{label("回应", "Replies")}</th>
                  <th scope="col">{label("均分", "Mean")}</th>
                </tr>
              </thead>
              <tbody>
                {phases.map(([phase, cn, en]) => {
                  const row = data.debate_phases?.[phase];
                  if (!row) return null;
                  return (
                    <tr className="border-t border-current/10" key={phase}>
                      <th className="py-2 text-left font-normal" scope="row">{label(cn, en)}</th>
                      <td>{row.speech_turns}</td>
                      <td>{row.skill_loads}</td>
                      <td>{row.challenges}</td>
                      <td>{row.replies}</td>
                      <td>{row.mean_dialogue_score?.toFixed(2) ?? "—"}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
          <p className="mt-1 text-text-sub">
            {label(
              "均分只统计可评分的质问与回应，排除兜底、改写和记录不一致的发言。— 表示缺少样本。",
              "Means exclude fallback, rewritten or unverified turns. A dash indicates no samples.",
            )}
          </p>
        </details>
      )}
    </section>
  );
}
