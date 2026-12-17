"use client";

import Shell from "@/components/table/Shell";
import "@/components/table/table.css";
import "./review.css";
import { AnalysisSummary } from "@/components/review/AnalysisSummary";
import Link from "next/link";
import { useParams, useSearchParams } from "next/navigation";
import { apiUrl } from "@/lib/api";
import { useAppContext } from "@/context/AppContext";
import { useReviewStatus } from "@/hooks/useReviewStatus";

export default function GameReportPage() {
  const params = useParams<{ id: string }>();
  const gameId = params.id;
  const room = useSearchParams().get("room");
  const { language } = useAppContext();
  const t = (zh: string, en: string) => (language === "zh" ? zh : en);
  const reviewStatus = useReviewStatus(gameId);
  const meta = reviewStatus.status;

  const htmlSrc = apiUrl(`/api/games/${gameId}/reviews/html`);
  const mdHref = apiUrl(`/api/games/${gameId}/reviews.md`);
  const replayJsonHref = apiUrl(`/api/replay/${gameId}.json?show_private=true`);

  return (
    <Shell table model>
      <main className="wrap reviewReader">
        <header>
          <div>
            <h1>{t("对局复盘", "Game Review")}</h1>
            <small>{t("牌局", "Match")} · {gameId.slice(0, 8)}</small>
          </div>
          <nav>
            {room && /^[0-9a-f-]{36}$/i.test(room) && <Link href={"/room/" + room + "/play?mode=ai"}>{t("回到本局", "Back to match")}</Link>}
            {reviewStatus.analysis && <Link href="/eval/dashboard" prefetch={false}>{t("跨局评测", "Compare matches")}</Link>}
            {meta.hasMarkdown && <a href={mdHref} download>{t("下载复盘", "Download review")}</a>}
            {meta.status === "ready" && <a href={replayJsonHref} download>{t("导出对局记录", "Export match")}</a>}
          </nav>
        </header>
        {meta.status === "ready" && (meta.grade === "reject" || meta.publishAllowed === false) && (
          <p className="text-sm text-danger" role="status">
            {t("本局复盘未通过发布审核。评分和记录仍可查看，仅供参考。", "This review was not approved for publication. Scores and records remain available for reference.")}
          </p>
        )}

        {reviewStatus.analysis && <AnalysisSummary data={reviewStatus.analysis} zh={language === "zh"} />}

        {reviewStatus.error && (
          <div className="reviewNotice">
            {reviewStatus.error === "failed" ? t("分析已停止，已生成的内容仍可查看。", "Analysis stopped. Saved results remain available.")
              : reviewStatus.error === "missing" ? t("找不到这局游戏，请检查复盘链接。", "This match was not found.")
              : reviewStatus.error === "waiting" ? t("后台仍在处理，已暂停自动刷新。", "Processing continues. Automatic refresh paused.")
              : t("暂时无法取得完整报告。", "Some review data is unavailable.")}
            <button className="ml-3 underline" onClick={reviewStatus.refresh}>{t("重新读取", "Refresh")}</button>
          </div>
        )}

        {reviewStatus.isLoading && (
          <div className="reviewNotice">
            {t("加载复盘报告中...", "Loading review...")}
          </div>
        )}

        {!reviewStatus.isLoading && !reviewStatus.error && meta.status !== "ready" && (
          <div className="reviewNotice">
            <div className="mx-auto mb-4 h-8 w-8 animate-spin rounded-full border-2 border-primary/30 border-t-primary" />
            <p className="font-semibold text-textPrimary mb-2">
              {t("复盘报告生成中", "Generating review")}
            </p>
            <p>
              {t(
                "正在整理发言、投票与关键决策，完成后会自动显示报告。",
                "The backend is preparing the review. This page will switch to the report when it is ready.",
              )}
            </p>
          </div>
        )}

        {!reviewStatus.isLoading && meta.hasHtml && (
          <div className="reportBody">
            <iframe
              src={htmlSrc}
              title={t("对局复盘 HTML", "Review HTML")}
              className="w-full"
              onLoad={(e) => {
                const frame = e.currentTarget;
                // Same-origin report expands with its disclosures. Cross-origin embeds retain a scroll area.
                const body = frame.contentDocument?.body;
                if (!body) return;
                const fit = () => { frame.style.height = Math.ceil(body.getBoundingClientRect().height) + 5 + "px"; };
                const resize = new ResizeObserver(fit);
                resize.observe(body);
                frame.contentWindow?.addEventListener("pagehide", () => resize.disconnect(), {once:true});
                fit();
              }}
            />
          </div>
        )}

        {!reviewStatus.isLoading && !meta.hasHtml && meta.hasMarkdown && (
          <div className="rounded-card border px-4 py-6 text-sm text-text-sub" style={{ borderColor: "var(--color-border)" }}>
            <p className="mb-3">
              {t(
                "本局只生成了 文字复盘，请点击「下载复盘」查看。",
                "Only Markdown was generated for this game. Use the Download MD button above.",
              )}
            </p>
          </div>
        )}
      </main>
    </Shell>
  );
}
