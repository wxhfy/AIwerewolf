"""Standalone review presentation. Render only the supplied match, never live global rankings."""

from __future__ import annotations

from decimal import ROUND_HALF_UP
from decimal import Decimal
from html import escape
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from backend.eval.track_b import PublishedReviewDocument

REPORT_CSS = Path(__file__).with_name("report.css").read_text(encoding="utf-8")


def _display_score(value: float) -> str:
    """Match Number.toFixed(1) on the same binary float, including exact ties."""
    return str(Decimal.from_float(value).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP))


def _label(value) -> str:
    label = str(value)
    return escape(
        {
            "wolf": "狼队",
            "village": "好人",
            "Guard": "守卫",
            "Villager": "村民",
            "Witch": "女巫",
            "Seer": "预言家",
            "Hunter": "猎人",
            "WhiteWolfKing": "白狼王",
            "Werewolf": "狼人",
            "Idiot": "白痴",
        }.get(label, label)
    )


class HTMLReviewRenderer:
    def render(self, document: PublishedReviewDocument) -> str:
        report = document.review_report
        scoreboard = list(report.get("scoreboard", []))
        player_reviews = list(report.get("player_reviews", []))
        turning_points = list(report.get("turning_points", []))
        counterfactuals = list(report.get("counterfactuals", []))
        bad_cases = list(report.get("bad_cases", []))
        mvp_results = list(report.get("mvp_results", []))
        strategy_suggestions = list(report.get("strategy_suggestions", []))
        validation = document.validation_result

        player_name_by_id = {p["id"]: p["name"] for p in document.replay_bundle.get("players", [])}
        total_players = len(document.replay_bundle.get("players", []))
        village_count = sum(1 for p in document.replay_bundle.get("players", []) if p.get("alignment") == "village")
        wolf_count = total_players - village_count
        winner = escape(str(report.get("winner", "unknown")))
        winner_label = {"wolf": "狼人阵营获胜", "village": "好人阵营获胜"}.get(winner, "对局结果待定")
        game_summary = escape(str(report.get("game_summary", "")))
        total_days = int(report.get("total_days", 0))
        total_events = int(report.get("total_events", 0))
        score_max = max([float(e.get("adjusted_final_score", 0)) for e in scoreboard] + [1.0])

        # ---- build sections ----
        seat_labels = {}
        for player in document.replay_bundle.get("players", []):
            seat = player.get("seat")
            if type(seat) is int and seat > 0 and isinstance(player.get("is_ai"), bool):
                seat_labels[player["id"]] = f"玩家 {seat}"
        scoreboard_html = self._build_scoreboard(scoreboard, score_max, seat_labels)
        mvp_html = self._build_mvp(mvp_results)
        player_reviews_html = self._build_player_reviews(player_reviews, score_max)
        turning_html = self._build_turning_points(turning_points)
        counterfactual_html = self._build_counterfactuals(
            counterfactuals, report.get("metadata", {}).get("counterfactual_audit")
        )
        bad_cases_html = self._build_bad_cases(bad_cases)
        strategy_html = self._build_strategies(strategy_suggestions)
        camp_html = self._build_camp(village_count, wolf_count)
        meta_html = self._build_meta(total_players or len(scoreboard), total_days, total_events, validation)
        suspicion_html = self._build_suspicion(document, player_name_by_id)
        speech_html = self._build_speech_acts(document)
        validation_html = self._build_validation(validation)

        return self._render_full_html(
            document,
            winner_label,
            game_summary,
            meta_html,
            mvp_html,
            scoreboard_html,
            player_reviews_html,
            turning_html,
            counterfactual_html,
            bad_cases_html,
            strategy_html,
            camp_html,
            suspicion_html,
            speech_html,
            validation_html,
        )

    # ── sub-renderers ─────────────────────────────────────────────

    def _build_meta(self, n_players, total_days, total_events, validation):
        passed = validation.get("publish_allowed")
        status = "已通过" if passed else "仅供参考"
        return f"""<div class="meta-card"><span class="meta-label">玩家</span><strong>{n_players} 人</strong></div>
<div class="meta-card"><span class="meta-label">历时</span><strong>{total_days} 天</strong></div>
<div class="meta-card"><span class="meta-label">事件</span><strong>{total_events} 条</strong></div>
<div class="meta-card"><span class="meta-label">校验</span><strong class="{"pass" if passed else "fail"}">{status}</strong></div>"""

    def _build_mvp(self, mvp_results):
        if not mvp_results:
            return ""
        cards = []
        awards = {"global_mvp": "全局", "winner_mvp": "胜方", "winning_camp_mvp": "胜方"}
        groups = {}
        for i, mvp in enumerate(mvp_results):
            player_id = mvp.get("player_id")
            key = ("player", player_id) if player_id else ("entry", i)
            groups.setdefault(key, []).append(mvp)
        for group in groups.values():
            mvp = group[0]
            labels = dict.fromkeys(awards.get(item.get("mvp_type"), "") for item in group)
            mtype = "与".join(filter(None, labels)) + " MVP"
            name = escape(str(mvp.get("player_name", "")))
            role = _label(mvp.get("role", ""))
            reason = escape(str(mvp.get("reason", "")))
            evidence = "".join(f"<li>{escape(str(e))}</li>" for e in mvp.get("evidence", [])[:3])
            cards.append(f"""<div class="mvp-card">
  <div class="mvp-type">{mtype}</div>
  <div class="mvp-name">{name} <span class="mvp-role">{role}</span></div>
  <p class="mvp-reason">{reason}</p>
  <ul class="mvp-evidence">{evidence}</ul>
</div>""")
        return f"""<section class="section" id="mvp">
<h2 class="section-title">关键人物</h2>
<div class="mvp-grid">{"".join(cards)}</div>
</section>"""

    def _build_scoreboard(self, scoreboard, score_max, seat_labels):
        rows = []
        for e in scoreboard:
            rank = int(e.get("rank", 0))
            medal = f"#{rank:02d}"
            label = seat_labels.get(e.get("player_id"))
            seat_html = f'<span class="sb-seat">{label}</span> ' if label else ""
            name = escape(str(e.get("player_name", "")))
            role = _label(e.get("role", ""))
            align = escape(str(e.get("alignment", "")))
            score = float(e.get("adjusted_final_score", 0))
            pct = (score / score_max) * 100
            side_cls = "wolf-side" if align == "wolf" else "village-side"
            rows.append(f"""<div class="sb-row">
  <span class="sb-medal">{medal}</span>
  <div class="sb-info">
    {seat_html}<span class="sb-name">{name}</span>
    <span class="sb-meta">{role} · <span class="{side_cls}">{_label(align)}</span></span>
  </div>
  <div class="sb-bar-track"><div class="sb-bar" style="width:{pct:.0f}%"></div></div>
  <span class="sb-score">{_display_score(score)}</span>
</div>""")
        return f"""<section class="section">
<h2 class="section-title">玩家评分榜</h2>
<div class="scoreboard">{"".join(rows)}</div>
</section>"""

    def _build_player_reviews(self, player_reviews, score_max):
        if not player_reviews:
            return ""
        cards = []
        for i, pr in enumerate(player_reviews):
            name = escape(str(pr.get("player_name", "")))
            role = _label(pr.get("role", ""))
            align = escape(str(pr.get("alignment", "")))
            overall = escape(str(pr.get("overall_summary", "")))
            score = float(pr.get("adjusted_final_score", 0))
            process = float(pr.get("process_score", 0))
            outcome = float(pr.get("outcome_bonus", 0))
            speech = escape(str(pr.get("speech_summary", "")))
            score_summary = escape(str(pr.get("score_summary", "")))
            pct = (score / score_max) * 100

            strengths = "".join(f"<li>{escape(str(s))}</li>" for s in pr.get("strengths", [])[:4])
            weaknesses = "".join(f"<li>{escape(str(w))}</li>" for w in pr.get("weaknesses", [])[:4])
            highlights = "".join(f"<li>{escape(str(h))}</li>" for h in pr.get("highlights", [])[:4])
            suggestions = "".join(f"<li>{escape(str(s))}</li>" for s in pr.get("suggestions", [])[:4])
            mistakes = "".join(f"<li>{escape(str(m))}</li>" for m in pr.get("mistakes", [])[:4])

            collapsed = "collapsed" if i >= 3 else ""
            cards.append(f"""<details class="player-card {collapsed}" {"open" if i < 3 else ""}>
<summary class="pc-summary">
  <span class="pc-index">#{i + 1}</span>
  <span class="pc-name">{name}</span>
  <span class="pc-role">{role} · {_label(align)}</span>
  <span class="pc-score-badge" style="--pct:{pct:.0f}%">{_display_score(score)}</span>
  <svg class="pc-chevron" viewBox="0 0 24 24"><path d="M6 9l6 6 6-6"/></svg>
</summary>
<div class="pc-body">
  <p class="pc-overall">{overall}</p>
  <div class="pc-score-grid">
    <div class="pc-score-item"><span class="pc-sl">过程分</span><strong>{_display_score(process)}</strong></div>
    <div class="pc-score-item"><span class="pc-sl">胜负标记（100 表示获胜）</span><strong>{_display_score(outcome)}</strong></div>
    <div class="pc-score-item"><span class="pc-sl">最终得分</span><strong>{_display_score(score)}</strong></div>
  </div>
  <p class="pc-speech">{speech}</p>
  <p class="pc-score-note">{score_summary}</p>
  {f'<div class="pc-col"><h4>优势</h4><ul>{strengths}</ul></div>' if strengths else ""}
  {f'<div class="pc-col"><h4>不足</h4><ul>{weaknesses}</ul></div>' if weaknesses else ""}
  {f'<div class="pc-col"><h4>亮点</h4><ul>{highlights}</ul></div>' if highlights else ""}
  {f'<div class="pc-col"><h4>建议</h4><ul>{suggestions}</ul></div>' if suggestions else ""}
  {f'<div class="pc-col"><h4>失误</h4><ul>{mistakes}</ul></div>' if mistakes else ""}
</div>
</details>""")
        return f"""<section class="section" id="player-reviews">
<h2 class="section-title">个人深度复盘</h2>
<div class="player-cards">{"".join(cards)}</div>
</section>"""

    def _build_turning_points(self, turning_points):
        if not turning_points:
            return '<section class="section"><h2 class="section-title">关键决策复盘</h2><p class="empty">暂无关键转折点</p></section>'
        items = []
        for tp in turning_points[:6]:
            day = tp.get("day", "?")
            title = escape(str(tp.get("title", "")))
            desc = escape(str(tp.get("description", "")))
            impact = float(tp.get("impact", 0))
            impact_cls = "impact-high" if impact >= 1.0 else "impact-mid" if impact >= 0.5 else "impact-low"
            related = ", ".join(str(p) for p in tp.get("related_players", [])[:3])
            evidence = "".join(f"<li>{escape(str(e))}</li>" for e in tp.get("evidence", [])[:2])
            items.append(f"""<div class="tp-card">
  <div class="tp-header">
    <span class="tp-day">D{day}</span>
    <span class="tp-title">{title}</span>
    <span class="tp-impact {impact_cls}">{impact:+.1f}</span>
  </div>
  <p class="tp-desc">{desc}</p>
  {f'<p class="tp-related">{related}</p>' if related else ""}
  {f'<ul class="tp-evidence">{evidence}</ul>' if evidence else ""}
</div>""")
        return f"""<section class="section" id="turning-points">
<h2 class="section-title">关键决策复盘</h2>
<div class="tp-grid">{"".join(items)}</div>
</section>"""

    def _build_counterfactuals(self, counterfactuals, audit=None):
        status = (audit or {}).get("status")
        if not counterfactuals:
            reason = {
                "missing_source": "缺少可核验的模型决策，未对玩家作推断。",
                "no_opportunity": "本局未找到满足条件的替代行动。",
                "failed": "部分推演计算失败，暂无可核验的结果。",
                "incomplete": "票据不完整或无法重现原放逐结果，已跳过对应推演。",
            }.get(status, "历史报告没有记录可用的推演依据。")
            return f'<section class="section"><h2 class="section-title">反事实推演</h2><p class="empty">{reason}</p></section>'
        warning = "<p>部分推演未完成，仅展示可核验的结果。</p>" if status == "partial" else ""
        if (audit or {}).get("incomplete_vote_days"):
            warning += "<p>有些轮次的票据不完整或无法重现原放逐结果，已跳过对应推演。</p>"
        labels = {
            "vote": "放逐投票",
            "skill": "技能使用",
            "seer_target": "查验目标",
            "guard_target": "守卫目标",
            "coordination": "团队配合",
            "speech_strategy": "发言策略",
            "info_release": "信息披露",
            "badge_election": "警长选举",
            "claim_timing": "身份声明时机",
            "stance_flip": "立场转变",
        }
        items = []
        for cf in sorted(counterfactuals, key=lambda c: c.get("counterfactual_type") != "vote")[:6]:
            kind = str(cf.get("counterfactual_type", cf.get("phase", "")))
            ctype = escape(labels.get(kind, kind))
            desc = escape(str(cf.get("expected_effect", cf.get("description", ""))))
            assumptions = cf.get("assumptions")
            legacy = assumptions if isinstance(assumptions, dict) else {}
            orig = escape(str(cf.get("original_decision") or legacy.get("original_decision") or ""))
            alt = escape(str(cf.get("alternative_decision") or legacy.get("alternative") or ""))
            method = {"exact_recalculation": "规则重算", "local_recalculation": "局部重算"}.get(
                cf.get("effect_type"), "策略推测"
            )
            facts = ""
            if cf.get("counterfactual_type") == "vote":
                facts = "".join(f"<li>{escape(str(x))}</li>" for x in cf.get("evidence", [])[:2])
                method += " · 按实际执行票推演"
            items.append(f"""<div class="cf-card">
  <div class="cf-type">{ctype}</div>
  <p class="cf-desc">{desc}</p>
  {f'<ul class="tp-evidence">{facts}</ul>' if facts else ""}
  <div class="cf-confidence">{method} · 仅讨论当时的局面，不预测整局胜负</div>
  {f'<div class="cf-compare"><span class="cf-orig">{orig}</span><span class="cf-arrow">→</span><span class="cf-alt">{alt}</span></div>' if orig and alt else ""}
</div>""")
        return f"""<section class="section" id="counterfactuals">
<h2 class="section-title">反事实推演</h2>{warning}
<div class="cf-grid">{"".join(items)}</div>
</section>"""

    def _build_bad_cases(self, bad_cases):
        if not bad_cases:
            return ""
        items = "".join(
            f"""<div class="bc-card">
  <span class="bc-player">{escape(str(b.get("player_name", "")))}</span>
  <span class="bc-severity">{escape(str(b.get("severity", "")))}</span>
  <p class="bc-desc">{escape(str(b.get("description", "")))}</p>
</div>"""
            for b in bad_cases[:5]
        )
        return f"""<section class="section" id="bad-cases">
<h2 class="section-title">关键失误</h2>
<div class="bc-grid">{items}</div>
</section>"""

    def _build_strategies(self, suggestions):
        if not suggestions:
            return ""
        items = "".join(
            f"""<div class="sg-card sg-{escape(str(s.get("priority", "medium")))}">
  <span class="sg-priority">{escape(str(s.get("priority", "medium")))}</span>
  <p class="sg-text">{escape(str(s.get("suggestion", "")))}</p>
  <span class="sg-target">→ {escape(str(s.get("target_type", "")))} · {escape(str(s.get("target", "")))}</span>
</div>"""
            for s in suggestions[:8]
        )
        return f"""<section class="section" id="strategies">
<h2 class="section-title">策略建议</h2>
<div class="sg-grid">{items}</div>
</section>"""

    def _build_camp(self, village_count, wolf_count):
        vpct = round(village_count / max(village_count + wolf_count, 1) * 100)
        return f"""<div class="panel">
<h2>阵营分布</h2>
<div class="camp-bar" style="--vpct:{vpct}%"></div>
<div class="camp-caption">好人 {village_count} · 狼人 {wolf_count}</div>
</div>"""

    def _build_suspicion(self, document, name_by_id):
        if not document.suspicion_matrix:
            return ""
        latest = document.suspicion_matrix[-1]["target_scores"]
        items = sorted(latest.items(), key=lambda x: x[1], reverse=True)
        rows = "".join(
            f"""<div class="row compact">
  <div class="row-head"><span class="name">{escape(name_by_id.get(pid, pid))}</span></div>
  <div class="bar-wrap"><div class="bar suspicion" style="width:{float(v) * 100:.0f}%"></div><span class="bar-value">{float(v):.2f}</span></div>
</div>"""
            for pid, v in items
        )
        return f"""<div class="panel">
<h2>公共怀疑矩阵（最终帧）</h2>
{rows}
</div>"""

    def _build_speech_acts(self, document):
        counts: dict[str, int] = {}
        for item in document.speech_acts:
            counts[item["stance"]] = counts.get(item["stance"], 0) + 1
        chips = (
            "".join(
                f'<div class="speech-chip"><span>{escape(s)}</span><strong>{c}</strong></div>'
                for s, c in sorted(counts.items(), key=lambda x: x[1], reverse=True)
            )
            or '<div class="speech-chip"><span>—</span><strong>0</strong></div>'
        )
        return f"""<div class="panel">
<h2>发言分类</h2>
<div class="speech-grid">{chips}</div>
</div>"""

    def _build_validation(self, validation):
        issues = validation.get("issues", [])
        grade = validation.get("grade")
        verdict = {"pass": "通过", "reject": "未通过", "warn": "有疑点"}.get(grade, "待核对")
        score = float(validation.get("score", 0))
        publish = "可发布" if validation.get("publish_allowed") else "仅供参考"
        issue_rows = "".join(
            f"<li><strong>{escape(i.get('gate', ''))}</strong><span>{escape(i.get('message', ''))}</span></li>"
            for i in issues[:6]
        ) or ("<li>无阻塞问题</li>" if validation.get("publish_allowed") else "<li>未通过校验，未提供详细原因。</li>")
        return f"""<section class="section" id="validation">
<h2 class="section-title">报告可信度校验</h2>
<div class="val-header">
  <span class="val-grade {"pass" if grade == "pass" else "fail"}">{verdict}</span>
  <span class="val-score">评分 {score:.2f}</span>
  <span class="val-publish">{publish}</span>
</div>
<ul class="clean">{issue_rows}</ul>
</section>"""

    def _render_full_html(
        self,
        document,
        winner_label,
        game_summary,
        meta_html,
        mvp_html,
        scoreboard_html,
        player_reviews_html,
        turning_html,
        counterfactual_html,
        bad_cases_html,
        strategy_html,
        camp_html,
        suspicion_html,
        speech_html,
        validation_html,
    ):
        version = (document.review_report.get("calibration_info") or {}).get("score_version")
        gid = escape(document.game_id)
        created = escape(str(document.created_at))
        published = escape(str(document.published_at or "-"))
        return f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8"/>
<meta name="viewport" content="width=device-width,initial-scale=1"/>
<title>Track B Review · AI Werewolf 复盘报告 · {gid[:8]}</title>
<style>{REPORT_CSS}</style>
</head>
<body>
<div class="report">
<header class="report-header">
  <h1 class="header-title">{winner_label}</h1>
  <p class="header-summary">{game_summary}</p>
  <p class="header-summary">玩家评分版本：{escape(str(version or "未标注"))}</p>
  <div class="meta-grid">{meta_html}</div>
</header>

{mvp_html}
{scoreboard_html}
{player_reviews_html}
{turning_html}
{counterfactual_html}
{bad_cases_html}

<div class="side-grid">{camp_html}{suspicion_html}{speech_html}</div>

{strategy_html}
{validation_html}

<div class="footer">生成时间　{created}　·　发布时间　{published}</div>
</div>
</body>
</html>"""
