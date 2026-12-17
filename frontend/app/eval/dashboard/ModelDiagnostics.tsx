type Side = { wins: number; games: number; win_rate: number | null };
type ActionRate = { count: number | null; observed: number; rate: number | null };
type Distribution = {
  observed: number;
  coverage: number | null;
  p50: number | null;
  p95: number | null;
};

export type Diagnostic = {
  model_name: string;
  provider: string;
  strategy_version: string;
  prompt_version: string;
  rule_pack_id: string;
  player_count: number;
  distinct_games: number;
  seats: number;
  decisions: number;
  requests: number;
  wolf: Side;
  village: Side;
  invalid: ActionRate;
  fallback: ActionRate;
  repair: ActionRate;
  tokens: Distribution & { total: number | null };
  latency_ms: Distribution;
};

function percent(value: number | null) {
  return value == null ? "未记录" : `${(value * 100).toFixed(1)}%`;
}

function dimension(value: string) {
  return value === "mixed" ? "混用" : value === "unknown" ? "未记录" : value;
}

function DiagnosticDetails({ row }: { row: Diagnostic }) {
  return (
    <details className="group border-t border-border text-sm tabular-nums [overflow-wrap:anywhere]">
      <summary className="flex cursor-pointer list-none items-center gap-3 rounded py-3 focus-visible:outline-offset-2 focus-visible:outline-primary [&::-webkit-details-marker]:hidden">
        <span className="grid min-w-0 flex-1 gap-1 md:grid-cols-[1fr_auto] md:items-baseline md:gap-x-4">
          <span className="font-semibold">{dimension(row.model_name)} <span className="text-xs font-normal text-text-sub">接口标识 {dimension(row.provider)}</span></span>
          <span className="flex flex-wrap gap-x-3 text-xs text-text-sub">
            <span>{row.distinct_games} 局 · {row.seats} 席</span>
            <span>{row.decisions} 条动作 · {row.requests} 次请求</span>
          </span>
          <span className="flex flex-wrap gap-x-3 text-xs leading-relaxed text-text-sub md:col-span-2">
            <span>策略 {dimension(row.strategy_version)}</span>
            <span>提示词 {dimension(row.prompt_version)}</span>
            <span>板子 {dimension(row.rule_pack_id)} · {row.player_count} 人</span>
          </span>
        </span>
        <svg aria-hidden="true" viewBox="0 0 16 16" className="size-4 shrink-0 text-primary group-open:rotate-180">
          <path d="m3 6 5 5 5-5" fill="none" stroke="currentColor" strokeWidth="1.6" />
        </svg>
      </summary>
      <div className="space-y-4 pb-4">
        <div className="grid gap-4 lg:grid-cols-[2fr_3fr]">
          <div>
            <h3 className="mb-2 text-xs text-text-sub">阵营胜率 · 胜局 / 该阵营有结果的局数</h3>
            <dl className="grid grid-cols-2 gap-2">
              {(["wolf", "village"] as const).map((side) => (
                <div key={side} className="rounded bg-background p-2">
                  <dt>{side === "wolf" ? "狼人" : "好人"}</dt>
                  <dd className="mt-1 font-semibold">
                    {row[side].games ? percent(row[side].win_rate) : "暂无对局"}
                  </dd>
                  {row[side].games > 0 && <dd className="text-xs text-text-sub">{row[side].wins} / {row[side].games}</dd>}
                </div>
              ))}
            </dl>
          </div>
          <div>
            <h3 className="mb-2 text-xs text-text-sub">动作占比 · 命中条数 / 该项有记录的动作数</h3>
            <dl className="grid grid-cols-3 gap-2">
              {(["invalid", "fallback", "repair"] as const).map((key) => (
                <div key={key} className="rounded bg-background p-2">
                  <dt className="text-xs sm:text-sm">{{ invalid: "最终非法", fallback: "兜底", repair: "修复" }[key]}</dt>
                  <dd className="mt-1 font-semibold">{percent(row[key].rate)}</dd>
                  {row[key].count != null && <dd className="text-xs text-text-sub">{row[key].count} / {row[key].observed}</dd>}
                </div>
              ))}
            </dl>
          </div>
        </div>
        <div className="grid gap-2 sm:grid-cols-2">
          {(["tokens", "latency_ms"] as const).map((key) => {
            const stats = row[key];
            return (
              <div key={key} className="rounded border border-border p-3">
                <h3 className="font-medium">
                  {key === "tokens" ? "输入与输出 Token" : "响应延迟（毫秒）"}
                </h3>
                <p className="my-1 text-xs text-text-sub">
                  请求覆盖 {stats.observed} / {row.requests}（{percent(stats.coverage)}）
                </p>
                {stats.p50 == null || stats.p95 == null ? "未记录" : (
                  <p className="flex flex-wrap gap-x-4 gap-y-1">
                    <span>P50 {stats.p50.toLocaleString("zh-CN")}</span>
                    <span>P95 {stats.p95.toLocaleString("zh-CN")}</span>
                    {key === "tokens" && row.tokens.total != null && (
                      <span>已记录合计 {row.tokens.total.toLocaleString("zh-CN")}</span>
                    )}
                  </p>
                )}
                {key === "latency_ms" && stats.p50 === 0 && (
                  <p className="mt-1 text-xs text-text-sub">部分供应商用 0 毫秒表示未测量。</p>
                )}
              </div>
            );
          })}
        </div>
        <p className="text-xs leading-relaxed text-text-sub">
          同局双方都有席位时各计一局。修复包括选项修复和发言改写，修复后动作可能合法。
          接口标识可能指兼容协议。一次请求可产生多条动作，用量和延迟按请求去重，数值冲突的指标不计入统计。
          P50 是中位数，约 95% 的记录不超过 P95。
          响应记录可能缺少重试和修复调用，无法反映完整耗时和费用。
        </p>
      </div>
    </details>
  );
}

export function ModelDiagnostics({ rows }: { rows?: Diagnostic[] }) {
  return (
    <section aria-labelledby="model-diagnostics" className="min-w-0 rounded-card border border-border bg-cardBackground p-4 shadow-card">
      <div className="flex items-baseline justify-between gap-3">
        <h2 id="model-diagnostics" className="text-base font-semibold">模型运行诊断</h2>
        {rows && rows.length > 0 && <span className="text-xs text-text-sub">{rows.length} 组 · 含兜底</span>}
      </div>
      {!rows || !rows.length ? (
        <p className="mt-2 text-sm text-text-sub">{rows ? "暂无可用于诊断的模型动作。" : "当前接口未提供诊断数据。"}</p>
      ) : (
        <>
          <p className="my-2 text-xs leading-relaxed text-text-sub">
            统计最近 500 局中有动作记录的模型席位，含混合对局和兜底动作。展开各组查看详情。
          </p>
          {rows.map((row) => (
            <DiagnosticDetails key={JSON.stringify([row.model_name, row.provider, row.strategy_version, row.prompt_version, row.rule_pack_id, row.player_count])} row={row} />
          ))}
        </>
      )}
    </section>
  );
}
