"use client";

import React, { useEffect, useMemo, useState } from "react";
import {
  Bar,
  BarChart,
  CartesianGrid,
  ErrorBar,
  Legend,
  ResponsiveContainer,
  Scatter,
  ScatterChart,
  Tooltip,
  XAxis,
  YAxis,
  ZAxis,
} from "recharts";
import Link from "next/link";
import { apiUrl } from "@/lib/api";
import { ModelDiagnostics, type Diagnostic } from "./ModelDiagnostics";

/**
 * Track B/C 评估总览页。固定布局，所有图表都从后端聚合 API + experiment JSON 读取。
 * 新一轮实验只需重新刷新页面，不必改前端代码。
 *
 * 数据源:
 *  - GET /api/eval/role-scores        — 真 LLM 评分区分度实验
 *  - GET /api/leaderboard/role_matrix — 模型、策略版本与角色
 *  - GET /api/metrics/aggregate       — Track B 持久层聚合
 */

type RoleScore = {
  role: string;
  variant: "good" | "bad" | string;
  seed: number | null;
  game_id: string | null;
  adjusted_final_score: number | null;
  role_task_score: number | null;
  mistakes: number;
  fallback: number;
  winner: string | null;
};

type PerRoleSummary = {
  role: string;
  good: ArmStats;
  bad: ArmStats;
  cohens_d_adjusted_final_score: number | null;
  welch_t_p_adjusted_final_score: number;
  cohens_d_role_task_score: number;
  welch_t_p_role_task_score: number;
  verdict: string;
};

type ArmStats = {
  adjusted_final_score: { n: number; mean: number | null; sd: number | null; min: number | null; max: number | null };
  role_task_score: { n: number; mean: number | null; sd: number | null; min: number | null; max: number | null };
  mistakes_per_game: { n: number; mean: number | null; sd: number | null; min: number | null; max: number | null };
};

type RoleScoresResponse = {
  available: boolean;
  summary: {
    threshold_d: number;
    threshold_roles: number;
    discriminating_count: number;
    total_roles: number;
    overall_pass: boolean;
    per_role: PerRoleSummary[];
  } | null;
  raw_counts: Record<string, Record<string, number>>;
  raw_records: RoleScore[];
  total_records: number;
};

type AggregateMetrics = {
  games: number;
  win_rate_by_role: Record<string, number>;
  track_b: {
    published_total: number;
    approved: number;
    by_status: Record<string, number>;
    avg_score: number;
  };
  track_c: {
    strategy_docs_total: number;
    by_status: Record<string, number>;
    by_doc_type: Record<string, number>;
    patches_total: number;
    by_patch_status: Record<string, number>;
    tournaments_total: number;
    accepted: number;
    rejected: number;
  };
  runtime?: {
    decision_count: number;
    validity_rate: number;
    llm_call_count: number;
  };
};

const COLOR_GOOD = "rgb(var(--color-village-rgb) / 0.95)";
const COLOR_BAD = "rgb(var(--color-danger-rgb) / 0.95)";
const COLOR_NEUTRAL = "rgb(var(--color-text-sub-rgb) / 0.7)";
const COLOR_GRID = "rgb(var(--color-text-sub-rgb) / 0.16)";
const COLOR_AXIS = "rgb(var(--color-text-sub-rgb) / 0.72)";
const COLOR_CARD = "var(--color-card)";
const COLOR_BORDER = "var(--color-border)";
const COLOR_TEXT = "rgb(var(--color-text-rgb) / 0.95)";
const TOOLTIP_STYLE = {
  backgroundColor: COLOR_CARD,
  border: `1px solid ${COLOR_BORDER}`,
  color: COLOR_TEXT,
};

type RoleMatrix = {
  diagnostics?: Diagnostic[];
  sample: { games: number; seats: number; unobserved_seats: number };
  agents: {
    agent_label: string;
    model_name: string;
    strategy_version: string;
    source: string;
    by_role: Record<string, {
      distinct_games: number;
      seats: number;
      wins: number;
      win_rate: number;
      interventions: number;
      decisions: number;
    }>;
  }[];
};

function ModelResults({ matrix }: { matrix: RoleMatrix }) {
  const names: Record<string, string> = {
    Villager: "村民", Witch: "女巫", Hunter: "猎人", Guard: "守卫", Seer: "预言家",
    Werewolf: "狼人", WhiteWolfKing: "白狼王", Idiot: "白痴",
  };
  const { games, seats, unobserved_seats: idle } = matrix.sample;
  const columns = ["独立局数", "胜席 / 席位", "席位胜率", "干预 / 决策"];
  const entries = matrix.agents.filter((a) => a.source === "model").flatMap((agent) =>
    Object.entries(agent.by_role).map(([role, stats]) => ({ agent, role, stats })),
  ).sort((a, b) => a.role.localeCompare(b.role) || b.stats.win_rate - a.stats.win_rate);
  return (
    <Panel title="模型与策略表现" subtitle={games + " 局 · " + seats + " 席"}>
      {entries.length ? (
        <table className="block w-full text-right text-sm tabular-nums md:table">
          <thead className="sr-only whitespace-nowrap text-xs text-text-sub md:not-sr-only md:table-header-group">
            <tr>{["角色", "模型与策略", ...columns].map((title, i) =>
              <th key={title} scope="col" className={i < 2 ? "py-2 pr-3 text-left" : "py-2 pl-4"}>{title}</th>
            )}</tr>
          </thead>
          <tbody className="block md:table-row-group">
            {entries.map(({ agent, role, stats: s }) => (
              <tr key={agent.agent_label + ":" + role}
                className="grid grid-cols-4 items-baseline gap-y-2 border-t border-border py-3 md:table-row">
                <th scope="row" className="whitespace-nowrap text-left md:pr-3">{names[role] || role}</th>
                <td className="col-span-3 min-w-0 text-left [overflow-wrap:anywhere] md:min-w-32 md:py-2 md:pr-3">
                  {agent.model_name || "未知模型"}
                  <span className="block text-xs text-text-sub">
                    {agent.strategy_version === "unknown" ? "未记录版本" : agent.strategy_version}
                  </span>
                </td>
                {[s.distinct_games, `${s.wins} / ${s.seats}`, `${(s.win_rate * 100).toFixed(1)}%`, `${s.interventions} / ${s.decisions}`]
                  .map((value, i) => (
                    <td key={columns[i]} className="text-center md:pl-4 md:text-right">
                      <span aria-hidden="true" className="block text-[11px] text-text-sub md:hidden">
                        {["局数", "胜席 / 席", "胜率", "干预 / 决策"][i]}
                      </span>
                      {value}
                    </td>
                  ))}
              </tr>
            ))}
          </tbody>
        </table>
      ) : <p className="text-sm text-text-sub">最近的对局中没有可核验的全模型对局。</p>}
      <p className="mt-2 text-xs leading-relaxed text-text-sub">
        按角色比较最近 500 局中的全模型对局。同局同角色的多个席位只算一局。规则改选、发言改写或重复检测等均计入干预。
        {idle > 0 && `另有 ${idle} 席首日出局且无决策，仅计入上方席位总数。`}
      </p>
    </Panel>
  );
}

export default function EvalDashboardPage() {
  const [matrix, setMatrix] = useState<RoleMatrix | null>(null);
  const [roleScores, setRoleScores] = useState<RoleScoresResponse | null>(null);
  const [aggregate, setAggregate] = useState<AggregateMetrics | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [refreshTick, setRefreshTick] = useState(0);
  const [lastRefreshAt, setLastRefreshAt] = useState("");

  useEffect(() => {
    let cancelled = false;
    async function loadAll() {
      setLoading(true);
      setError("");
      try {
        async function read<T>(path: string): Promise<T | null> {
          try {
            const response = await fetch(apiUrl(path));
            return response.ok ? await response.json() : null;
          } catch {
            return null;
          }
        }
        const [scores, metrics, board] = await Promise.all([
          read<RoleScoresResponse>("/api/eval/role-scores"),
          read<AggregateMetrics>("/api/metrics/aggregate?limit_games=500"),
          read<RoleMatrix>("/api/leaderboard/role_matrix?limit_games=500"),
        ]);
        if (cancelled) return;
        setRoleScores(scores);
        setAggregate(metrics);
        setMatrix(board);
        const unavailable = [!metrics && "复盘统计", !scores && "对照实验"].filter(Boolean);
        if (unavailable.length) setError(unavailable.join("、") + "暂时不可用，可稍后刷新。");
      } finally {
        if (!cancelled) {
          setLastRefreshAt(new Date().toLocaleTimeString("zh-CN", { hour12: false }));
          setLoading(false);
        }
      }
    }
    loadAll();
    return () => {
      cancelled = true;
    };
  }, [refreshTick]);

  // ------------- chart data builders -------------
  const roleScoreChartData = useMemo(() => {
    const perRole = roleScores?.summary?.per_role || [];
    return perRole.map((row) => {
      const goodMean = row.good.adjusted_final_score.mean;
      const goodSd = row.good.adjusted_final_score.sd ?? 0;
      const badMean = row.bad.adjusted_final_score.mean;
      const badSd = row.bad.adjusted_final_score.sd ?? 0;
      return {
        role: row.role,
        good_mean: goodMean == null ? null : Number(goodMean.toFixed(2)),
        good_sd: Number(goodSd.toFixed(2)),
        bad_mean: badMean == null ? null : Number(badMean.toFixed(2)),
        bad_sd: Number(badSd.toFixed(2)),
        cohens_d: row.cohens_d_adjusted_final_score == null ? null : Number(row.cohens_d_adjusted_final_score.toFixed(2)),
        verdict: row.verdict,
      };
    });
  }, [roleScores]);

  const rawScatterData = useMemo(() => {
    const recs = roleScores?.raw_records || [];
    return recs.filter((rec) => rec.adjusted_final_score != null && roleScoreChartData.some((r) => r.role === rec.role)).map((rec) => ({
      role: rec.role,
      variant: rec.variant,
      x: roleScoreChartData.findIndex((r) => r.role === rec.role) + 1,
      y: rec.adjusted_final_score,
      mistakes: rec.mistakes,
      seed: rec.seed,
      fill: rec.variant === "good" ? COLOR_GOOD : COLOR_BAD,
    }));
  }, [roleScores, roleScoreChartData]);

  // ------------- KPIs -------------
  const kpis = useMemo(() => {
    const tb = aggregate?.track_b;
    const summary = roleScores?.summary;
    return {
      published: tb?.published_total ?? "—",
      approved: tb?.approved,
      avgScore: tb?.published_total ? tb.avg_score.toFixed(2) : "—",
      discriminating: summary
        ? `${summary.discriminating_count}/${summary.total_roles}`
        : "—",
      discriminationPass: summary?.overall_pass,
      experimentGames: roleScores?.total_records ?? "—",
    };
  }, [aggregate, roleScores]);

  return (
    <div className="mx-auto min-h-screen max-w-6xl space-y-5 bg-background p-3 text-textPrimary sm:p-6">
      <header className="flex items-center justify-between border-b border-border pb-4">
        <div>
          <Link className="text-xs font-semibold text-primary hover:underline" href="/arena" prefetch={false}>← 返回大厅</Link>
          <h1 className="mt-1 text-2xl font-semibold">对局评测</h1>
          <p className="mt-1 text-sm text-text-sub">
            最近查看 · {lastRefreshAt || "加载中"}
          </p>
        </div>
        <div className="flex shrink-0 items-center gap-3">
          <button
            onClick={() => setRefreshTick((t) => t + 1)}
            className="rounded-card border border-primary/20 bg-primary px-3 py-2 text-sm font-medium text-white transition hover:bg-primaryHover"
          >
            刷新
          </button>
        </div>
      </header>

      {error && (
        <div className="rounded-card border border-danger/30 bg-danger/10 p-3 text-sm text-danger">
          {error}
        </div>
      )}

      {/* KPI strip */}
      <section className="grid grid-cols-2 md:grid-cols-4 gap-3">
        <Kpi label="复盘报告" value={kpis.published} sub={kpis.approved == null ? undefined : `允许发布 ${kpis.approved} 份`} />
        <Kpi label="复盘校验均分" value={kpis.avgScore} sub="满分 1 分" />
        <Kpi
          label="评分区分度"
          value={kpis.discriminating}
          sub={kpis.discriminationPass == null ? "暂无结论" : kpis.discriminationPass ? "达到标准" : "未达标准"}
          accent={kpis.discriminationPass ? COLOR_GOOD : COLOR_NEUTRAL}
        />
        <Kpi label="对照实验" value={kpis.experimentGames} sub="可用样本数" />
      </section>

      {matrix ? <ModelResults matrix={matrix} /> : !loading && (
        <p className="text-sm text-text-sub">模型榜单暂时不可用，请稍后刷新。</p>
      )}
      {matrix && <ModelDiagnostics rows={matrix.diagnostics} />}

      {/* Chart row 1: per-role score discrimination */}
      {roleScores && <section className="grid grid-cols-1 xl:grid-cols-2 gap-6">
        <Panel title="角色策略对照" subtitle="复盘得分 · 满分 100 分">
          {roleScoreChartData.length === 0 ? (
            <EmptyState label="暂无按角色汇总的对照结果" />
          ) : (
            <ResponsiveContainer width="100%" height={300}>
              <BarChart data={roleScoreChartData}>
                <CartesianGrid strokeDasharray="3 3" stroke={COLOR_GRID} />
                <XAxis dataKey="role" stroke={COLOR_AXIS} />
                <YAxis domain={[0, 100]} stroke={COLOR_AXIS} />
                <Tooltip
                  contentStyle={TOOLTIP_STYLE}
                  labelStyle={{ color: COLOR_TEXT }}
                />
                <Legend />
                <Bar dataKey="good_mean" name="参考组均分" fill={COLOR_GOOD}>
                  <ErrorBar dataKey="good_sd" stroke={COLOR_GOOD} strokeWidth={1.5} />
                </Bar>
                <Bar dataKey="bad_mean" name="失误组均分" fill={COLOR_BAD}>
                  <ErrorBar dataKey="bad_sd" stroke={COLOR_BAD} strokeWidth={1.5} />
                </Bar>
              </BarChart>
            </ResponsiveContainer>
          )}
          <DiscriminationTable rows={roleScoreChartData} />
        </Panel>

        <Panel title="每局角色得分" subtitle="每个点代表一条实验记录">
          {rawScatterData.length === 0 ? (
            <EmptyState label="暂无可展示的实验得分" />
          ) : (
            <ResponsiveContainer width="100%" height={300}>
              <ScatterChart>
                <CartesianGrid strokeDasharray="3 3" stroke={COLOR_GRID} />
                <XAxis
                  type="number"
                  dataKey="x"
                  ticks={roleScoreChartData.map((_, i) => i + 1)}
                  tickFormatter={(idx: number) => roleScoreChartData[idx - 1]?.role || ""}
                  stroke={COLOR_AXIS}
                  domain={[0.5, roleScoreChartData.length + 0.5]}
                />
                <YAxis type="number" dataKey="y" domain={[0, 100]} stroke={COLOR_AXIS} />
                <ZAxis range={[60, 60]} />
                <Tooltip
                  cursor={{ strokeDasharray: "3 3" }}
                  contentStyle={TOOLTIP_STYLE}
                  labelStyle={{ color: COLOR_TEXT }}
                  formatter={(value: any, name: any) => [value, name ?? ""]}
                />
                <Legend />
                <Scatter name="参考组" data={rawScatterData.filter((d) => d.variant === "good")} fill={COLOR_GOOD} />
                <Scatter name="失误组" data={rawScatterData.filter((d) => d.variant === "bad")} fill={COLOR_BAD} />
              </ScatterChart>
            </ResponsiveContainer>
          )}
        </Panel>
      </section>}

      <footer className="border-t border-border pt-4 text-xs text-text-sub">
        {loading ? "加载中…" : "复盘统计覆盖全部报告，模型榜单与对照实验分别统计。"}
      </footer>
    </div>
  );
}

function Kpi({
  label,
  value,
  sub,
  accent,
}: {
  label: string;
  value: string | number;
  sub?: string;
  accent?: string;
}) {
  return (
    <div className="min-w-0 rounded-card border border-border bg-cardBackground p-4 shadow-card">
      <div className="text-xs tracking-wide text-text-sub">{label}</div>
      <div
        className="mt-1 text-2xl font-semibold text-textPrimary"
        style={accent ? { color: accent } : undefined}
      >
        {value}
      </div>
      {sub && <div className="mt-1 text-xs text-text-sub/75">{sub}</div>}
    </div>
  );
}

function Panel({
  title,
  subtitle,
  children,
}: {
  title: string;
  subtitle?: string;
  children: React.ReactNode;
}) {
  return (
    <div className="min-w-0 rounded-card border border-border bg-cardBackground p-4 shadow-card">
      <div className="mb-3 flex items-baseline justify-between gap-3">
        <h2 className="text-base font-semibold text-textPrimary">{title}</h2>
        {subtitle && <span className="text-xs text-text-sub/75">{subtitle}</span>}
      </div>
      {children}
    </div>
  );
}

function EmptyState({ label }: { label: string }) {
  return (
    <div className="flex min-h-28 items-center justify-center rounded-card border border-dashed border-border text-sm text-text-sub/75">
      {label}
    </div>
  );
}

function DiscriminationTable({ rows }: { rows: any[] }) {
  if (rows.length === 0) return null;
  return (
    <div className="mt-3 overflow-x-auto">
      <table className="w-full text-xs text-text-sub">
        <thead>
          <tr className="border-b border-border text-text-sub/75">
            <th className="py-1 text-left">角色</th>
            <th className="py-1 text-right">参考组</th>
            <th className="py-1 text-right">失误组</th>
            <th className="py-1 text-right">Cohen&apos;s d</th>
            <th className="py-1 text-left pl-3">区分度</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((row) => (
            <tr key={row.role} className="border-b border-border/40">
              <td className="py-1">{row.role}</td>
              <td className="py-1 text-right">{row.good_mean ?? "—"}</td>
              <td className="py-1 text-right">{row.bad_mean ?? "—"}</td>
              <td className="py-1 text-right">{row.cohens_d ?? "—"}</td>
              <td
                className="py-1 pl-3"
                style={{
                  color:
                    row.verdict === "DISCRIMINATES"
                      ? COLOR_GOOD
                      : row.verdict === "INCONCLUSIVE"
                      ? COLOR_NEUTRAL
                      : COLOR_BAD,
                }}
              >
                {row.verdict === "DISCRIMINATES" ? "可区分" : row.verdict === "INCONCLUSIVE" ? "待验证" : row.verdict}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
