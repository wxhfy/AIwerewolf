import type { MatchAnalysis } from "@/hooks/useReviewStatus";

export function AnalysisSummary({ data, zh }: { data: MatchAnalysis; zh: boolean }) {
  const { job, scoring_tiers: tiers, strategy_counts: strategy } = data;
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
      </div>
    </section>
  );
}
