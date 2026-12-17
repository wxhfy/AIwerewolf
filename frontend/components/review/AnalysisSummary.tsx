import type { MatchAnalysis } from "@/hooks/useReviewStatus";

export function AnalysisSummary({ data, zh }: { data: MatchAnalysis; zh: boolean }) {
  const { job, scoring_tiers: tiers, strategy_counts: strategy } = data;
  const debate = data.debate_quality;
  const play = data.interactions;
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
  const reasons: Record<string, string> = {
    missing_source: label("找不到原话", "Missing source"),
    ambiguous_target: label("提问对象不明", "Unclear target"),
    indirect_mention: label("只被顺带提到", "Indirect mention"),
    unsupported_reply: label("回应依据不足", "Unsupported reply"),
    echo: label("重复问题", "Repeated question"),
    other: label("其他", "Other"),
  };
  const notes = phases.flatMap(([phase, cn, en]) => {
    const row = data.debate_phases?.[phase];
    const issues = Object.entries(row?.evidence_rejections ?? {})
      .filter(([, n]) => n > 0)
      .map(([key, n]) => `${reasons[key] ?? reasons.other} ${n}`);
    const bystanders = row?.bystander_turns ?? 0;
    if (!issues.length && !bystanders) return [];
    return [{ phase, title: label(cn, en), issues, bystanders }];
  });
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
    <section className="reviewAnalysis border-y border-current/20 py-3 text-sm text-textPrimary" aria-live="polite">
      <div className="reviewFigures">
        <div>
          <h2 className="font-semibold">
            {label("已评分决策", "Scored decisions")} · {count} / {data.decision_count}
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
            <h2 className="font-semibold">
              {label("公开质问与回应", "Challenges and replies")} · {quality(debate.mean_score, debate.scored_turns)}
              {debate.scored_turns > 0 && " / 1"}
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
                  <th scope="col">{label("证据初筛", "Evidence")}</th>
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
                      <td>
                        {row.evidence_checked && row.evidence_passed != null
                          ? `${row.evidence_passed}/${row.evidence_checked}`
                          : "—"}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
          {notes.length > 0 && (
            <div className="my-2 border-l-2 border-current/20 pl-3 leading-relaxed">
              <h3 className="font-semibold">{label("哪些发言没有通过", "Excluded exchanges")}</h3>
              {notes.map(({ phase, title, issues, bystanders }) => (
                <p key={phase} className="mt-1">
                  <span className="mr-3 font-medium">{title}</span>
                  {issues.join(" · ")}
                  {bystanders > 0 && (
                    <span className="block">
                      {label(
                        `另有 ${bystanders} 次只被顺带提到，未计入回应和初筛。`,
                        `${bystanders} incidental mentions excluded from replies and evidence checks.`,
                      )}
                    </span>
                  )}
                </p>
              ))}
            </div>
          )}
          <p className="mt-1 text-text-sub">
            {label(
              "均分只统计可评分的质问与回应，排除兜底、改写和记录不一致的发言。— 表示缺少样本。",
              "Means exclude fallback, rewritten or unverified turns. A dash indicates no samples.",
            )}
          </p>
          <p className="mt-1 text-text-sub">
            {label(
              "证据初筛显示通过数 / 检查数。质问须有出处，回应须对题。通过后还需跨局验证。",
              "Evidence shows passed / checked. Questions need a source and replies must stay on topic. Cross-match validation follows.",
            )}
          </p>
        </details>
      )}
      <details className="scoreGuide">
        <summary>
          <strong>{label("玩家得分怎么算", "How player scores work")}</strong>
          <span>{label("满分 100 · 角色任务占 40 分，阵营获胜占 10 分", "Out of 100 · Role objectives 40, team victory 10")}</span>
        </summary>
        {/* Reading guide for MetricsCalculator and FinalScoreCalculator. Never recompute a stored score here. */}
        <p>{label(
          "按现行规则，先看六项表现，再扣失误分。旧局保留当时的评分。",
          "The current rules weigh six components before deducting mistakes. Earlier matches retain their original scores.",
        )}</p>
        <dl>
          {[
            [label("角色任务", "Role objectives"), 40],
            [label("投票", "Voting"), 20],
            [label("发言", "Speech"), 10],
            [label("技能", "Skills"), 10],
            [label("生存", "Survival"), 10],
            [label("阵营获胜", "Team victory"), 10],
          ].map(([name, points]) => (
            <div key={name}><dt>{name}</dt><dd>{points}</dd></div>
          ))}
        </dl>
        <p>{label(
          "过程分把胜负以外的表现折算到百分制。「胜负加成」显示 100 表示获胜，计入总分的是 10 分。两栏不能直接相加。",
          "Process is scored out of 100 without the match outcome. A victory marker of 100 contributes 10 points. Do not add the two columns.",
        )}</p>
        <p>{label(
          "每次轻微、重大、致命失误分别扣 8、18、32 分，累计最多扣 95 分。复盘再根据关键票等证据调整，加分和扣分各不超过 10 分，最终得分在 0 至 100 之间。",
          "Minor, major and critical mistakes cost 8, 18 and 32 points respectively, capped at 95 total. Evidence such as decisive votes can add or subtract up to 10 review points each way. Final scores range from 0 to 100.",
        )}</p>
      </details>
      {play && (play.model_actions > 0 || play.replies_with_vote > 0) && (
        <details className="reviewBallots mt-3 border-t border-current/10 pt-2 text-xs">
          <summary className="cursor-pointer py-1 font-semibold">
            {label("从发言到落票", "From talk to ballot")}
            <span>
              {play.replies_with_stance > 0
                ? label(`投给所怀疑的玩家 ${play.votes_matching_stance}/${play.replies_with_stance}`,
                    `Voted for stated suspect ${play.votes_matching_stance}/${play.replies_with_stance}`)
                : label(`可核对的回应 ${play.replies_with_vote} 次`, `Replies linked to votes ${play.replies_with_vote}`)}
              {play.vote_changes.length > 0 && label(
                ` · 放逐票改选 ${play.vote_changes.length} 次`, ` · Changed exile votes ${play.vote_changes.length}`,
              )}
            </span>
          </summary>
          <div className="mt-2 grid gap-2 leading-relaxed sm:grid-cols-2">
            <div>
              <strong>{label("白天对质", "Day discussion")}</strong>
              <p>{label(
                `有 ${play.replies_with_vote} 次回应能对上当天的后续投票。每名玩家每天只取最后一次回应。`,
                `${play.replies_with_vote} final replies matched to a later ballot that day, at most one per player and day.`,
              )}</p>
              {play.replies_with_stance > 0 && <p>{label(
                `其中 ${play.replies_with_stance} 次只怀疑一人，下一张放逐票投给该玩家 ${play.votes_matching_stance} 次。`,
                `${play.votes_matching_stance} of ${play.replies_with_stance} single-suspect replies matched the next exile vote.`,
              )}</p>}
            </div>
            {play.night_choices > 0 && <div>
              <strong>{label("狼队夜议", "Night coordination")}</strong>
              <p>{label(
                `${play.night_choices} 次夜间选择中，${play.proposals_seen} 次已看到队友提议，${play.proposal_matches} 次目标一致。同票无法证明谁说服了谁。`,
                `${play.proposals_seen} of ${play.night_choices} choices followed a visible proposal. ${play.proposal_matches} matched a proposal. Agreement alone does not prove influence.`,
              )}</p>
            </div>}
          </div>
          {!!play.reply_ballots?.length && (
            <div className="mt-2">
              <strong>{label("对质前后", "Before and after the question")}</strong>
              <ol className="replyBallots">
                {play.reply_ballots.map((r) => (
                  <li key={r.day + "-" + r.speaker}>
                    <span>{label(`第 ${r.day} 天 · ${r.asker} 号问 ${r.speaker} 号`,
                      `Day ${r.day} · Seat ${r.asker} asked seat ${r.speaker}`)}</span>
                    <strong>{r.after == null
                      ? label("无法判断", "No clear suspect")
                      : r.after === r.executed
                        ? label("票向一致", "Matched")
                        : label("另投他人", "Voted elsewhere")}</strong>
                    <span>{label("怀疑对象", "Suspect")} {r.before ?? "—"} → {r.after ?? "—"}</span>
                    <span>{label(`${r.pk ? "加赛" : "放逐"}投给 ${r.executed} 号`,
                      `${r.pk ? "Tie-break" : "Exile"} vote for ${r.executed}`)}</span>
                  </li>
                ))}
              </ol>
              <p className="text-text-sub">{label(
                "仅根据公开发言识别。— 表示没有找到唯一的怀疑对象。票向变化可能另有原因。",
                "Based on public speech. A dash means no single suspect was identified. Votes can change for other reasons.",
              )}</p>
            </div>
          )}
          {play.model_actions > 0 && <p className="mt-3">
            <strong>{label("规则改选", "Policy changes")} {play.policy_changes}
            {" · "}{label("发言改写", "Rewritten turns")} {play.speech_rewrites}</strong>
          </p>}
          {play.vote_changes.length > 0 && (
            <ul className="mt-2 divide-y divide-current/10 border-y border-current/10">
              {play.vote_changes.map((v, i) => (
                <li key={i} className="flex flex-wrap justify-between gap-x-3 py-1 tabular-nums">
                  <span>{label(`第 ${v.day} 天 · ${v.pk ? "加赛" : "放逐"} · 玩家 ${v.seat}`,
                    `Day ${v.day} · ${v.pk ? "Tie-break" : "Exile"} · Seat ${v.seat}`)}</span>
                  <span>{label(`模型原选 ${v.original} 号 → 实际投给 ${v.executed} 号`,
                    `Model chose ${v.original} → Voted for ${v.executed}`)}</span>
                </li>
              ))}
            </ul>
          )}
          {play.model_actions > 0 && <p className="mt-2 text-text-sub">{label(
            "改选总数包含夜间行动。明细只列能核对原选和实际票向的放逐票。",
            "Changes include night actions. Only verified changes to exile ballots appear here.",
          )}</p>}
        </details>
      )}
    </section>
  );
}
