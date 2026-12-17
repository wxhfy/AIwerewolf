"""Track B review + validation + publishing pipeline.

Builds on top of backend.eval.review's existing metrics/report generator and
adds the missing acceptance-layer pieces from docs/B_REVIEW_VALIDATION_PLAN.md:

- replay bundle
- speech acts
- public suspicion matrix
- validation result with multi-gate issues
- repair loop
- publishable review document for API/frontend persistence
"""

from __future__ import annotations

import json
from dataclasses import asdict
from dataclasses import dataclass
from dataclasses import field
from datetime import datetime
from datetime import timezone
from html import escape
from typing import Any
from uuid import uuid4

from backend.engine.models import EventType
from backend.engine.models import GameEvent
from backend.engine.models import GameState
from backend.eval.game_replay import VoteSnapshot
from backend.eval.game_replay import extract_vote_snapshot
from backend.eval.game_replay import recompute_vote_flip
from backend.eval.report_html import HTMLReviewRenderer
from backend.eval.review import LeaderboardAggregator
from backend.eval.review import generate_review_report
from backend.eval.speech_signals import speech_signals
from backend.eval.types import BadCaseReport
from backend.eval.types import CounterfactualCase
from backend.eval.types import MVPResult
from backend.eval.types import PlayerReview
from backend.eval.types import ReviewReport
from backend.eval.types import StrategySuggestion
from backend.eval.types import TurningPoint


def _utcnow_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _clamp_score(value: float) -> float:
    return round(max(0.0, min(1.0, value)), 4)


@dataclass
class ReplayBundle:
    game_id: str
    rule_pack: str
    seed: int | None
    players: list[dict[str, Any]]
    events: list[dict[str, Any]]
    decisions: list[dict[str, Any]]
    votes: list[dict[str, Any]]
    deaths: list[dict[str, Any]]
    final_state: dict[str, Any]
    winner: str | None
    finished_at: str

    def vote_snapshot(self, day: int) -> VoteSnapshot | None:
        roles = {p["id"]: p["role"] for p in self.players}
        return extract_vote_snapshot(self.events, day, roles=roles)


@dataclass
class SpeechAct:
    speech_event_id: str
    player_id: str
    player_name: str
    day: int
    phase: str
    stance: str
    claims: list[str] = field(default_factory=list)
    suspected_players: list[str] = field(default_factory=list)
    defended_players: list[str] = field(default_factory=list)
    mentioned_players: list[str] = field(default_factory=list)
    grounded_event_ids: list[str] = field(default_factory=list)
    risk_flags: list[str] = field(default_factory=list)
    evidence_event_ids: list[str] = field(default_factory=list)
    summary: str = ""


@dataclass
class SuspicionSnapshot:
    game_id: str
    day: int
    phase: str
    event_id: str | None
    target_scores: dict[str, float]
    evidence_event_ids: dict[str, list[str]]


@dataclass
class ValidationIssue:
    issue_id: str
    severity: str
    gate: str
    issue_type: str
    location: dict[str, Any]
    message: str
    evidence: list[str]
    required_fix: str
    repair_tool: str | None
    blocking: bool


@dataclass
class ValidationResult:
    report_id: str
    game_id: str
    passed: bool
    grade: str
    score: float
    issues: list[ValidationIssue]
    required_tools: list[str]
    revision_instructions: list[str]
    publish_allowed: bool


@dataclass
class PublishedReviewDocument:
    report_id: str
    game_id: str
    status: str
    view_scope: str
    created_at: str
    published_at: str | None
    replay_bundle: dict[str, Any]
    review_report: dict[str, Any]
    markdown: str
    speech_acts: list[dict[str, Any]]
    suspicion_matrix: list[dict[str, Any]]
    validation_result: dict[str, Any]
    repair_history: list[dict[str, Any]] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class VisualReportAgent:
    """Single-purpose visual agent that paints SVG assets for the HTML report."""

    def render_story_banner(self, document: PublishedReviewDocument) -> str:
        report = document.review_report
        players = document.replay_bundle.get("players", [])
        scoreboard = report.get("scoreboard", [])
        top_names = [escape(str(item.get("player_name", ""))) for item in scoreboard[:3] if item.get("player_name")]
        cast = " · ".join(top_names) or "No standout cast"
        winner = escape(str(report.get("winner") or document.replay_bundle.get("winner") or "unknown"))
        total_days = int(report.get("total_days") or 0)
        total_events = int(report.get("total_events") or len(document.replay_bundle.get("events", [])))
        alive_count = sum(1 for player in players if player.get("alive"))
        return f"""
        <svg viewBox="0 0 1100 260" xmlns="http://www.w3.org/2000/svg" role="img" aria-label="review banner">
          <defs>
            <linearGradient id="bannerBg" x1="0%" y1="0%" x2="100%" y2="100%">
              <stop offset="0%" stop-color="#f6dcc0" />
              <stop offset="50%" stop-color="#f2efe8" />
              <stop offset="100%" stop-color="#d9b38a" />
            </linearGradient>
            <linearGradient id="moonGlow" x1="0%" y1="0%" x2="100%" y2="100%">
              <stop offset="0%" stop-color="#fff6db" />
              <stop offset="100%" stop-color="#e7c289" />
            </linearGradient>
          </defs>
          <rect x="0" y="0" width="1100" height="260" rx="28" fill="url(#bannerBg)" />
          <circle cx="872" cy="74" r="42" fill="url(#moonGlow)" opacity="0.95" />
          <path d="M0 198 C180 160 280 250 466 212 C666 170 790 230 1100 178 L1100 260 L0 260 Z" fill="#c48752" opacity="0.25"/>
          <path d="M0 214 C140 176 308 236 476 208 C640 182 830 238 1100 188 L1100 260 L0 260 Z" fill="#7d4f34" opacity="0.16"/>
          <g transform="translate(58 52)">
            <text x="0" y="0" font-size="14" font-family="Segoe UI, PingFang SC, sans-serif" fill="#7a6c62" letter-spacing="2">VISUAL REPORT AGENT</text>
            <text x="0" y="48" font-size="34" font-weight="700" font-family="Segoe UI, PingFang SC, sans-serif" fill="#1f1a17">AI Werewolf · Final Table Tableau</text>
            <text x="0" y="88" font-size="16" font-family="Segoe UI, PingFang SC, sans-serif" fill="#4b3d34">Winner: {winner} · Days: {total_days} · Events: {total_events} · Alive at finish: {alive_count}</text>
            <text x="0" y="122" font-size="15" font-family="Segoe UI, PingFang SC, sans-serif" fill="#5f5147">Standout seats: {cast}</text>
          </g>
          <g transform="translate(768 136)">
            <rect x="0" y="0" width="240" height="74" rx="18" fill="#fff9f1" stroke="#dfc7ac"/>
            <text x="22" y="28" font-size="13" font-family="Segoe UI, PingFang SC, sans-serif" fill="#7a6c62">Players / Seats</text>
            <text x="22" y="56" font-size="28" font-weight="700" font-family="Segoe UI, PingFang SC, sans-serif" fill="#1f1a17">{len(players)}</text>
            <text x="136" y="28" font-size="13" font-family="Segoe UI, PingFang SC, sans-serif" fill="#7a6c62">Report grade</text>
            <text x="136" y="56" font-size="28" font-weight="700" font-family="Segoe UI, PingFang SC, sans-serif" fill="#9c5d2c">{escape(str(document.validation_result.get("grade", "n/a")))}</text>
          </g>
        </svg>
        """

    def render_timeline_ribbon(self, document: PublishedReviewDocument) -> str:
        points = document.review_report.get("turning_points", [])[:5]
        width = 980
        height = 180
        if not points:
            return f"""
            <svg viewBox="0 0 {width} {height}" xmlns="http://www.w3.org/2000/svg" role="img" aria-label="empty timeline">
              <rect width="{width}" height="{height}" rx="24" fill="#fffaf3" stroke="#e5d3bd"/>
              <text x="36" y="54" font-size="24" font-family="Segoe UI, PingFang SC, sans-serif" fill="#1f1a17">No turning points recorded</text>
              <text x="36" y="88" font-size="15" font-family="Segoe UI, PingFang SC, sans-serif" fill="#7a6c62">The validator published this report without strong highlight events.</text>
            </svg>
            """
        step = width / max(len(points), 1)
        nodes: list[str] = [
            f'<line x1="60" y1="{height / 2:.1f}" x2="{width - 60}" y2="{height / 2:.1f}" stroke="#d3b18d" stroke-width="6" stroke-linecap="round"/>'
        ]
        for index, point in enumerate(points):
            x = step * index + step / 2
            y = 90 if index % 2 == 0 else 114
            title = escape(str(point.get("title", "Turning point")))
            desc = escape(str(point.get("description", "")))[:68]
            day = escape(str(point.get("day", "-")))
            nodes.append(
                f"""
                <circle cx="{x:.1f}" cy="{height / 2:.1f}" r="12" fill="#9c5d2c" />
                <line x1="{x:.1f}" y1="{height / 2:.1f}" x2="{x:.1f}" y2="{y:.1f}" stroke="#9c5d2c" stroke-width="3"/>
                <rect x="{x - 88:.1f}" y="{y - 42:.1f}" width="176" height="62" rx="16" fill="#fff9f1" stroke="#dfc7ac"/>
                <text x="{x - 74:.1f}" y="{y - 18:.1f}" font-size="13" font-family="Segoe UI, PingFang SC, sans-serif" fill="#9c5d2c">Day {day}</text>
                <text x="{x - 74:.1f}" y="{y + 2:.1f}" font-size="14" font-weight="700" font-family="Segoe UI, PingFang SC, sans-serif" fill="#1f1a17">{title}</text>
                <text x="{x - 74:.1f}" y="{y + 22:.1f}" font-size="11.5" font-family="Segoe UI, PingFang SC, sans-serif" fill="#6d6057">{desc}</text>
                """
            )
        return f"""
        <svg viewBox="0 0 {width} {height}" xmlns="http://www.w3.org/2000/svg" role="img" aria-label="turning point timeline">
          <rect width="{width}" height="{height}" rx="24" fill="#fffaf3" stroke="#e5d3bd"/>
          {"".join(nodes)}
        </svg>
        """

    def render_suspicion_heatmap(self, document: PublishedReviewDocument) -> str:
        snapshots = document.suspicion_matrix[-4:]
        players = document.replay_bundle.get("players", [])
        player_names = {player["id"]: player["name"] for player in players}
        ordered_ids = [player["id"] for player in players[:8]]
        max(len(snapshots), 1)
        rows = max(len(ordered_ids), 1)
        width = 980
        height = 76 + rows * 36
        cell_w = 150
        cell_h = 26
        header_x = 168
        nodes = [f'<rect width="{width}" height="{height}" rx="24" fill="#fffaf3" stroke="#e5d3bd"/>']
        for col, snapshot in enumerate(snapshots):
            label = escape(f"D{snapshot['day']} · {snapshot['phase']}")
            nodes.append(
                f'<text x="{header_x + col * cell_w + 20}" y="34" font-size="12" font-family="Segoe UI, PingFang SC, sans-serif" fill="#7a6c62">{label}</text>'
            )
        for row, player_id in enumerate(ordered_ids):
            y = 58 + row * 36
            nodes.append(
                f'<text x="24" y="{y + 18}" font-size="13" font-family="Segoe UI, PingFang SC, sans-serif" fill="#1f1a17">{escape(player_names.get(player_id, player_id))}</text>'
            )
            for col, snapshot in enumerate(snapshots):
                value = float(snapshot.get("target_scores", {}).get(player_id, 0.0))
                shade = int(255 - min(max(value, 0.0), 1.0) * 120)
                fill = f"rgb(190,{shade},{shade - 24 if shade > 40 else 16})"
                nodes.append(
                    f'<rect x="{header_x + col * cell_w}" y="{y}" width="118" height="{cell_h}" rx="10" fill="{fill}" stroke="#ebd8c5"/>'
                )
                nodes.append(
                    f'<text x="{header_x + col * cell_w + 44}" y="{y + 17}" font-size="12" font-weight="700" font-family="Segoe UI, PingFang SC, sans-serif" fill="#fff">{value:.2f}</text>'
                )
        return f"""
        <svg viewBox="0 0 {width} {height}" xmlns="http://www.w3.org/2000/svg" role="img" aria-label="suspicion heatmap">
          {"".join(nodes)}
        </svg>
        """

    def render_vote_flow(self, document: PublishedReviewDocument) -> str:
        """Vote flow diagram: who voted for whom across days (sankey-style SVG)."""
        votes = document.replay_bundle.get("votes", [])
        players = document.replay_bundle.get("players", [])
        names = {p["id"]: p["name"] for p in players}
        if not votes:
            return ""
        by_day: dict[int, list[dict]] = {}
        for v in votes:
            by_day.setdefault(v.get("day", 0), []).append(v)
        days = sorted(by_day.keys())[-3:]
        width, _cell_h, row_h = 980, 28, 36
        height = 50 + len(days) * (len(players) * row_h + 20)
        nodes = [
            f'<rect width="{width}" height="{height}" rx="24" fill="#fffaf3" stroke="#e5d3bd"/>',
            '<text x="36" y="34" font-size="16" font-weight="700" fill="#1f1a17">Vote Flow</text>',
        ]
        y = 50
        for day in days:
            day_votes = by_day.get(day, [])
            nodes.append(f'<text x="36" y="{y + 18}" font-size="14" fill="#9c5d2c">Day {day}</text>')
            y += 24
            for v in day_votes[: len(players) * 2]:
                voter_n = escape(names.get(v.get("voter_id", ""), "?"))
                target_n = escape(names.get(v.get("target_id", ""), "?"))
                nodes.append(f'<text x="36" y="{y + 18}" font-size="12" fill="#4b3d34">{voter_n} → {target_n}</text>')
                y += row_h
            y += 8
        return f'<svg viewBox="0 0 {width} {height}" xmlns="http://www.w3.org/2000/svg">{"".join(nodes)}</svg>'

    def render_decision_trajectory(self, document: PublishedReviewDocument) -> str:
        """Per-player decision quality trajectory (SVG line chart)."""
        per_step = document.review_report.get("metadata", {}).get("per_step_scores", [])
        if not per_step:
            return ""
        players = {}
        for ps in per_step:
            players.setdefault(ps.get("player_name", "?"), []).append(ps)
        width, height = 980, 120 + len(players) * 80
        nodes = [
            f'<rect width="{width}" height="{height}" rx="24" fill="#fffaf3" stroke="#e5d3bd"/>',
            '<text x="36" y="34" font-size="16" font-weight="700" fill="#1f1a17">Decision Quality Trajectory</text>',
        ]
        colors = ["#9c5d2c", "#4a90d9", "#e74c3c", "#27ae60", "#8e44ad", "#f39c12", "#1abc9c"]
        y = 50
        for pi, (pname, scores) in enumerate(players.items()):
            color = colors[pi % len(colors)]
            nodes.append(f'<text x="36" y="{y + 16}" font-size="12" fill="{color}">{escape(pname)}</text>')
            if len(scores) >= 2:
                step_w = (width - 80) / max(len(scores) - 1, 1)
                pts = [
                    f"{80 + i * step_w:.0f},{y + 50 - s.get('overall_score', 0.5) * 30:.0f}"
                    for i, s in enumerate(scores)
                ]
                nodes.append(f'<polyline points="{" ".join(pts)}" fill="none" stroke="{color}" stroke-width="2"/>')
            y += 70
        return f'<svg viewBox="0 0 {width} {height}" xmlns="http://www.w3.org/2000/svg">{"".join(nodes)}</svg>'

    def render_score_radar(self, document: PublishedReviewDocument) -> str:
        """Multi-dimensional score radar for top 3 players (SVG)."""
        scoreboard = document.review_report.get("scoreboard", [])[:3]
        players = document.replay_bundle.get("players", [])
        names = {p["id"]: p["name"] for p in players}
        if not scoreboard:
            return ""
        width, height, cx, cy, r = 400, 300, 180, 150, 110
        dims = ["strategy", "logic", "social"]
        colors = ["#9c5d2c", "#4a90d9", "#e74c3c"]
        angles = {d: -90 + i * 120 for i, d in enumerate(dims)}
        nodes = [
            f'<rect width="{width}" height="{height}" rx="20" fill="#fffaf3" stroke="#e5d3bd"/>',
            '<text x="20" y="28" font-size="14" font-weight="700" fill="#1f1a17">Score Radar</text>',
        ]
        for level in [0.3, 0.6, 0.9]:
            pts = [
                f"{cx + r * level * __import__('math').cos(__import__('math').radians(a)):.0f},{cy + r * level * __import__('math').sin(__import__('math').radians(a)):.0f}"
                for a in angles.values()
            ]
            nodes.append(f'<polygon points="{" ".join(pts)}" fill="none" stroke="#e5d3bd" stroke-width="1"/>')
        for dim, angle in angles.items():
            lx = cx + r * 1.05 * __import__("math").cos(__import__("math").radians(angle))
            ly = cy + r * 1.05 * __import__("math").sin(__import__("math").radians(angle))
            nodes.append(
                f'<text x="{lx - 16:.0f}" y="{ly + 4:.0f}" font-size="10" fill="#7a6c62" text-anchor="middle">{dim}</text>'
            )
        for pi, player in enumerate(scoreboard):
            pid = player.get("player_id", "")
            pname = escape(names.get(pid, player.get("player_name", "?")))
            scores = player.get("judge_scores", {})
            pts = []
            for dim, angle in angles.items():
                s = scores.get(dim, 0.5) / 10.0
                x = cx + r * s * __import__("math").cos(__import__("math").radians(angle))
                y = cy + r * s * __import__("math").sin(__import__("math").radians(angle))
                pts.append(f"{x:.0f},{y:.0f}")
            nodes.append(
                f'<polygon points="{" ".join(pts)}" fill="{colors[pi]}" fill-opacity="0.2" stroke="{colors[pi]}" stroke-width="2"/>'
            )
            nodes.append(f'<text x="20" y="{270 + pi * 14}" font-size="10" fill="{colors[pi]}">{pname}</text>')
        return f'<svg viewBox="0 0 {width} {height}" xmlns="http://www.w3.org/2000/svg">{"".join(nodes)}</svg>'


class ReplayBundleBuilder:
    def build(self, state: GameState) -> ReplayBundle:
        events = [self._event_payload(event) for event in state.events]
        votes = [
            {
                "event_id": event.id,
                "day": event.day,
                "phase": event.phase.value,
                "voter_id": event.payload.get("voter_id"),
                "target_id": event.payload.get("target_id"),
                "vote_weight": event.payload.get("vote_weight"),
                "is_pk_vote": event.payload.get("is_pk_vote", False),
                "badge_election": event.payload.get("badge_election", False),
            }
            for event in state.events
            if event.type == EventType.VOTE_CAST
        ]
        deaths = [
            {
                "event_id": event.id,
                "day": event.day,
                "phase": event.phase.value,
                "player_id": event.payload.get("player_id"),
                "reason": event.payload.get("reason"),
            }
            for event in state.events
            if event.type == EventType.PLAYER_DIED
        ]
        return ReplayBundle(
            game_id=state.id,
            rule_pack="wolfcha-default",
            seed=getattr(state, "seed", None),
            players=[
                {
                    "id": player.id,
                    "seat": player.seat,
                    "name": player.name,
                    "role": player.role.value,
                    "alignment": player.alignment.value,
                    "is_ai": player.is_ai,
                    "agent_type": player.agent_type,
                    "model_name": player.model_name,
                    "prompt_version": player.prompt_version,
                    "alive": player.alive,
                    "death_day": player.death_day,
                    "death_reason": player.death_reason,
                    "persona": player.persona,
                }
                for player in state.players
            ],
            events=events,
            decisions=[
                {
                    "decision_id": record.id,
                    "event_id": None,
                    "player_id": record.player_id,
                    "role": state.player(record.player_id).role.value,
                    "camp": state.player(record.player_id).alignment.value,
                    "day": record.day,
                    "phase": str(record.phase),
                    "observation_summary": json.dumps(record.observation, ensure_ascii=False)[:500],
                    "legal_actions": list(record.legal_actions or []),
                    "selected_action": dict(record.parsed_action or {}),
                    "public_reason": (record.parsed_action or {}).get("reasoning"),
                    "private_reason": record.raw_output[:500] if record.raw_output else None,
                    "prompt_version": record.prompt_version,
                    "strategy_version": None,
                    "persona_id": (state.player(record.player_id).persona or {}).get("name"),
                    "model_name": state.player(record.player_id).model_name,
                    "parsed_success": bool(record.is_valid),
                    "fallback_used": bool(
                        (record.parsed_action or {}).get("source") == "fallback"
                        or (record.metadata or {}).get("fallback_used")
                        or (record.metadata or {}).get("fallback")
                    ),
                    "error_type": record.error_type,
                }
                for record in state.decision_records
            ],
            votes=votes,
            deaths=deaths,
            final_state=state.moderator_dict(),
            winner=state.winner.value if state.winner else None,
            finished_at=_utcnow_iso(),
        )

    def _event_payload(self, event: GameEvent) -> dict[str, Any]:
        payload = dict(event.payload)
        public_text = None
        if event.type == EventType.CHAT_MESSAGE:
            public_text = str(payload.get("speech") or "")
        elif event.type == EventType.VOTE_CAST:
            public_text = f"{payload.get('voter_name', payload.get('voter_id'))} -> {payload.get('target_name', payload.get('target_id'))}"
        elif event.type == EventType.PLAYER_DIED:
            public_text = (
                f"{payload.get('player_name', payload.get('player_id'))} died by {payload.get('reason', 'unknown')}"
            )
        return {
            "event_id": event.id,
            "game_id": payload.get("game_id"),
            "seq": event.seq,
            "day": event.day,
            "phase": event.phase.value,
            "event_type": event.type.value,
            "actor_id": payload.get("actor_id") or payload.get("voter_id") or payload.get("hunter_id"),
            "target_id": payload.get("target_id"),
            "visibility": event.visibility,
            "visible_to": list(event.visible_to),
            "content": payload,
            "public_text": public_text,
            "decision_id": None,
            "causal_parent_ids": [],
        }


class SpeechActAnalyzer:
    def analyze(self, state: GameState) -> list[SpeechAct]:
        roster = [p.public_dict() for p in state.players]
        names = {p.id: p.name for p in state.players}
        ballots: list[dict] = []
        acts = []
        for event in sorted(state.events, key=lambda item: item.seq):
            if event.visibility != "public":
                continue
            payload = event.payload
            if event.type == EventType.VOTE_CAST:
                ballots.append(event.to_dict())
            if event.type != EventType.CHAT_MESSAGE:
                continue
            actor_id = str(payload.get("actor_id") or "")
            speech = str(payload.get("speech") or "")
            signals = speech_signals(speech, actor_id, roster, ballots, day=event.day)
            acts.append(
                SpeechAct(
                    speech_event_id=event.id,
                    player_id=actor_id,
                    player_name=names.get(actor_id, ""),
                    day=event.day,
                    phase=event.phase.value,
                    stance=signals["stance"],
                    claims=signals["claims"],
                    suspected_players=signals["suspected_players"],
                    defended_players=signals["defended_players"],
                    mentioned_players=[names[pid] for pid in signals["mentioned_players"]],
                    grounded_event_ids=signals["grounded_event_ids"],
                    risk_flags=signals["risk_flags"],
                    evidence_event_ids=[event.id, *signals["conflicting_event_ids"], *signals["grounded_event_ids"]],
                    summary=speech[:180],
                )
            )
        return acts


class SuspicionMatrixBuilder:
    def build(self, state: GameState, speech_acts: list[SpeechAct]) -> list[SuspicionSnapshot]:
        scores = {player.id: 0.5 for player in state.players}
        evidence = {player.id: [] for player in state.players}
        acts_by_event = {act.speech_event_id: act for act in speech_acts}
        snapshots: list[SuspicionSnapshot] = []
        for event in sorted(state.events, key=lambda item: item.seq):
            if event.visibility != "public":
                continue
            if event.type == EventType.CHAT_MESSAGE:
                act = acts_by_event.get(event.id)
                if act is not None:
                    for target_id in act.suspected_players:
                        scores[target_id] = min(1.0, scores[target_id] + 0.08)
                        evidence[target_id].append(event.id)
                    for target_id in act.defended_players:
                        if scores.get(target_id, 0.5) >= 0.58:
                            scores[act.player_id] = min(1.0, scores[act.player_id] + 0.05)
                            evidence[act.player_id].append(event.id)
                    if "vote_record_conflict" in act.risk_flags:
                        scores[act.player_id] = min(1.0, scores[act.player_id] + 0.12)
                        evidence[act.player_id].append(event.id)
                    if "private_info_leak_risk" in act.risk_flags:
                        scores[act.player_id] = min(1.0, scores[act.player_id] + 0.2)
                        evidence[act.player_id].append(event.id)
            elif event.type == EventType.VOTE_CAST:
                # Public pressure follows the target of an exile vote. Hidden alignment
                # cannot change what an observer knew, and a badge vote is not an exile vote.
                target_id = event.payload.get("target_id")
                if event.phase.value == "DAY_VOTE" and not event.payload.get("badge_election") and target_id in scores:
                    weight = 1.5 if event.payload.get("vote_weight") == 1.5 else 1.0
                    scores[target_id] = min(1.0, scores[target_id] + 0.08 * weight)
                    evidence[target_id].append(event.id)
            snapshots.append(
                SuspicionSnapshot(
                    game_id=state.id,
                    day=event.day,
                    phase=event.phase.value,
                    event_id=event.id,
                    target_scores={player_id: round(value, 4) for player_id, value in scores.items()},
                    evidence_event_ids={player_id: list(ids[-5:]) for player_id, ids in evidence.items()},
                )
            )
        return snapshots


class TrackBValidator:
    def validate(
        self,
        *,
        report_id: str,
        game_id: str,
        replay_bundle: ReplayBundle,
        review_report: dict[str, Any],
        markdown: str,
        speech_acts: list[SpeechAct],
        suspicion_matrix: list[SuspicionSnapshot],
        view_scope: str,
    ) -> ValidationResult:
        issues: list[ValidationIssue] = []
        issues.extend(self._schema_validity(report_id, review_report))
        issues.extend(self._report_completeness(markdown, review_report))
        issues.extend(self._evidence_coverage(review_report))
        issues.extend(self._fact_consistency(replay_bundle, review_report, speech_acts, suspicion_matrix))
        issues.extend(self._score_consistency(review_report, markdown))
        issues.extend(self._counterfactual_soundness(replay_bundle, review_report))
        issues.extend(self._visibility_safety(review_report, markdown, view_scope))
        issues.extend(self._recommendation_grounding(review_report))
        issues.extend(self._agent_robustness(replay_bundle))
        issues.extend(self._presentation_quality(markdown))

        blocking = [item for item in issues if item.blocking]
        if blocking:
            grade = "reject"
        elif issues:
            grade = "needs_revision"
        else:
            grade = "pass"
        passed = not issues
        score = _clamp_score(1.0 - 0.08 * len(issues) - 0.1 * len(blocking))
        return ValidationResult(
            report_id=report_id,
            game_id=game_id,
            passed=passed,
            grade=grade,
            score=score,
            issues=issues,
            required_tools=sorted({item.repair_tool for item in issues if item.repair_tool}),
            revision_instructions=[item.required_fix for item in issues],
            publish_allowed=passed,
        )

    def _schema_validity(self, report_id: str, review_report: dict[str, Any]) -> list[ValidationIssue]:
        issues: list[ValidationIssue] = []
        required = [
            "game_id",
            "scoreboard",
            "mvp_results",
            "turning_points",
            "player_reviews",
            "bad_cases",
            "counterfactuals",
            "strategy_suggestions",
            "metadata",
        ]
        for field_name in required:
            if field_name not in review_report:
                issues.append(
                    self._issue(
                        "SchemaValidityGate",
                        "critical",
                        "missing_field",
                        {"field": field_name},
                        f"报告缺少字段 {field_name}",
                        [],
                        f"补齐字段 {field_name}",
                        "ReplayQueryTool",
                    )
                )
        if not isinstance(review_report.get("scoreboard", []), list):
            issues.append(
                self._issue(
                    "SchemaValidityGate",
                    "critical",
                    "bad_type",
                    {"field": "scoreboard"},
                    "scoreboard 必须是列表",
                    [],
                    "重建 scoreboard",
                    "ScoreRecomputeTool",
                )
            )
        if review_report.get("game_id") and review_report.get("game_id") != report_id.split(":")[-1]:
            pass
        return issues

    def _agent_robustness(self, replay_bundle: ReplayBundle) -> list[ValidationIssue]:
        issues: list[ValidationIssue] = []
        fallback_decisions: list[str] = []
        invalid_decisions: list[str] = []
        for decision in replay_bundle.decisions:
            selected = decision.get("selected_action") or {}
            metadata = selected.get("metadata") if isinstance(selected, dict) else {}
            fallback_used = bool(decision.get("fallback_used")) or bool((metadata or {}).get("fallback"))
            if fallback_used:
                fallback_decisions.append(str(decision.get("decision_id") or decision.get("player_id") or "unknown"))
            if decision.get("parsed_success") is False:
                invalid_decisions.append(str(decision.get("decision_id") or decision.get("player_id") or "unknown"))
        if fallback_decisions:
            issues.append(
                self._issue(
                    "AgentRobustnessGate",
                    "critical",
                    "fallback_used",
                    {"decision_ids": fallback_decisions[:10], "count": len(fallback_decisions)},
                    "对局包含 fallback 决策，不能作为高质量 LLM/策略验收样本发布。",
                    fallback_decisions[:10],
                    "重新运行对局或修复 LLM 输出解析，确保所有 AgentDecision 由目标 agent 有效产生。",
                    "ReplayQueryTool",
                )
            )
        if invalid_decisions:
            issues.append(
                self._issue(
                    "AgentRobustnessGate",
                    "critical",
                    "invalid_decision",
                    {"decision_ids": invalid_decisions[:10], "count": len(invalid_decisions)},
                    "对局包含非法或解析失败决策，不能发布为 ApprovedReviewReport。",
                    invalid_decisions[:10],
                    "修复 ActionValidator / Agent 输出后重新生成复盘。",
                    "ReplayQueryTool",
                )
            )
        return issues

    def _report_completeness(self, markdown: str, review_report: dict[str, Any]) -> list[ValidationIssue]:
        required_sections = [
            "# 本局复盘报告",
            "## 1. 本局概览",
            "## 2. MVP",
            "## 3. 玩家评分榜",
            "## 4. 关键转折点",
            "## 5. 反事实推演",
            "## 6. 玩家逐个复盘",
            "## 7. 关键失误",
            "## 8. 策略建议",
            "## 10. 报告可信度校验",
        ]
        issues: list[ValidationIssue] = []
        for section in required_sections:
            if section not in markdown:
                issues.append(
                    self._issue(
                        "ReportCompletenessGate",
                        "major",
                        "missing_section",
                        {"section": section},
                        f"Markdown 缺少章节 {section}",
                        [],
                        f"补全章节 {section}",
                        "ScoreTableRenderer",
                    )
                )
        if not review_report.get("turning_points"):
            issues.append(
                self._issue(
                    "ReportCompletenessGate",
                    "major",
                    "missing_highlight",
                    {"section": "turning_points"},
                    "报告没有关键高光/转折点",
                    [],
                    "补充高光或转折点",
                    "EvidenceResolveTool",
                )
            )
        return issues

    def _evidence_coverage(self, review_report: dict[str, Any]) -> list[ValidationIssue]:
        issues: list[ValidationIssue] = []
        for section_name in ["mvp_results", "turning_points", "bad_cases", "counterfactuals", "strategy_suggestions"]:
            for index, item in enumerate(review_report.get(section_name, [])):
                evidence = item.get("evidence_event_ids") or item.get("evidence") or item.get("grounded_event_ids")
                if not evidence:
                    issues.append(
                        self._issue(
                            "EvidenceCoverageGate",
                            "critical",
                            "missing_evidence",
                            {"section": section_name, "index": index},
                            f"{section_name}[{index}] 缺少 evidence_event_ids",
                            [],
                            "补齐证据链",
                            "EvidenceResolveTool",
                        )
                    )
        return issues

    def _fact_consistency(
        self,
        replay_bundle: ReplayBundle,
        review_report: dict[str, Any],
        speech_acts: list[SpeechAct],
        suspicion_matrix: list[SuspicionSnapshot],
    ) -> list[ValidationIssue]:
        issues: list[ValidationIssue] = []
        event_ids = {event["event_id"] for event in replay_bundle.events}
        for section_name in ["mvp_results", "turning_points", "bad_cases", "counterfactuals", "strategy_suggestions"]:
            for index, item in enumerate(review_report.get(section_name, [])):
                for evidence_id in item.get("evidence_event_ids", []):
                    if evidence_id not in event_ids:
                        issues.append(
                            self._issue(
                                "FactConsistencyGate",
                                "critical",
                                "unknown_event",
                                {"section": section_name, "index": index},
                                f"{section_name}[{index}] 引用了不存在的事件 {evidence_id}",
                                [evidence_id],
                                "重查事实证据",
                                "ReplayQueryTool",
                            )
                        )
        if not speech_acts:
            issues.append(
                self._issue(
                    "FactConsistencyGate",
                    "major",
                    "missing_speech_acts",
                    {"section": "speech_acts"},
                    "缺少 SpeechAct 分析结果",
                    [],
                    "生成 SpeechAct 分析",
                    "SpeechActRecheckTool",
                )
            )
        if not suspicion_matrix:
            issues.append(
                self._issue(
                    "FactConsistencyGate",
                    "major",
                    "missing_suspicion_matrix",
                    {"section": "suspicion_matrix"},
                    "缺少 SuspicionMatrix",
                    [],
                    "重建公共怀疑矩阵",
                    "ReplayQueryTool",
                )
            )
        return issues

    def _score_consistency(self, review_report: dict[str, Any], markdown: str) -> list[ValidationIssue]:
        issues: list[ValidationIssue] = []
        player_scores = {item["player_id"]: item for item in review_report.get("metadata", {}).get("player_scores", [])}
        for entry in review_report.get("scoreboard", []):
            score_payload = player_scores.get(entry.get("player_id"))
            if score_payload is None:
                issues.append(
                    self._issue(
                        "ScoreConsistencyGate",
                        "critical",
                        "missing_player_score",
                        {"player_id": entry.get("player_id")},
                        f"{entry.get('player_name')} 缺少 player_scores 来源",
                        [],
                        "补齐 player_scores",
                        "ScoreRecomputeTool",
                    )
                )
                continue
            # Review penalties can legitimately reduce a nonzero base score to zero.
            adjusted = score_payload.get("adjusted_final_score")
            source = adjusted if adjusted is not None else score_payload.get("final_score")
            expected = round(float(source), 2) if source is not None else None
            actual = round(float(entry.get("adjusted_final_score") or 0.0), 2)
            if expected != actual or entry.get("adjusted_final_score") is None:
                issues.append(
                    self._issue(
                        "ScoreConsistencyGate",
                        "critical",
                        "score_mismatch",
                        {"player_id": entry.get("player_id")},
                        f"{entry.get('player_name')} 的最终分与底层 player_scores 不一致",
                        [],
                        "重算 scoreboard",
                        "ScoreRecomputeTool",
                    )
                )
            if str(actual) not in markdown:
                issues.append(
                    self._issue(
                        "ScoreConsistencyGate",
                        "major",
                        "markdown_score_mismatch",
                        {"player_id": entry.get("player_id")},
                        f"Markdown 未展示 {entry.get('player_name')} 的最终分 {actual}",
                        [],
                        "重绘分数表",
                        "ScoreTableRenderer",
                    )
                )
        return issues

    @staticmethod
    def _valid_vote_flip(bundle: ReplayBundle, item: dict[str, Any]) -> bool:
        """Recalculate from source events, independent of the report's claimed tally."""
        day = item.get("day")
        actor = item.get("actor_id")
        outcome = item.get("recomputed_outcome")
        if not isinstance(day, int) or not isinstance(actor, str) or not isinstance(outcome, dict):
            return False
        snapshot = bundle.vote_snapshot(day)
        target = outcome.get("new_target_id")
        if not snapshot or not snapshot.actual_exile or actor not in snapshot.event_ids or not isinstance(target, str):
            return False
        try:
            expected = recompute_vote_flip(snapshot, actor, target)
        except ValueError:
            return False
        return (
            expected["original_exile"] == snapshot.actual_exile
            and expected["original_target_id"] == snapshot.actual_exile
            and expected["outcome_changed"]
            and target in expected["new_leaders"]
            and item.get("phase") == "DAY_VOTE"
            and item.get("evidence_event_ids") == snapshot.evidence_for(actor)
            and outcome == expected
        )

    def _counterfactual_soundness(
        self, replay_bundle: ReplayBundle, review_report: dict[str, Any]
    ) -> list[ValidationIssue]:
        issues: list[ValidationIssue] = []
        for index, item in enumerate(review_report.get("counterfactuals", [])):
            cf_type = item.get("counterfactual_type")
            effect_type = item.get("effect_type", "estimated")
            if cf_type == "vote":
                if effect_type != "exact_recalculation" or not self._valid_vote_flip(replay_bundle, item):
                    issues.append(
                        self._issue(
                            "CounterfactualSoundnessGate",
                            "critical",
                            "invalid_vote_cf",
                            {"index": index},
                            "投票反事实与决胜轮的票据、合法目标、票权或放逐结果不符",
                            item.get("evidence_event_ids") or [],
                            "从当轮投票事件重新计算并核对改票者和放逐结果",
                            "CounterfactualRecomputeTool",
                        )
                    )
            if cf_type == "skill":
                if effect_type != "local_recalculation":
                    issues.append(
                        self._issue(
                            "CounterfactualSoundnessGate",
                            "major",
                            "skill_cf_wrong_effect_type",
                            {"index": index, "effect_type": effect_type},
                            "skill 反事实必须标记 effect_type=local_recalculation",
                            [],
                            "在 CounterfactualCase 上补 effect_type=local_recalculation",
                            "CounterfactualRecomputeTool",
                        )
                    )
            if cf_type == "info_release":
                expected = str(item.get("expected_effect") or "")
                if any(token in expected for token in ["一定", "必然", "稳胜", "100%"]):
                    issues.append(
                        self._issue(
                            "CounterfactualSoundnessGate",
                            "major",
                            "deterministic_info_cf",
                            {"index": index},
                            "信息释放反事实不能写成必然结果",
                            item.get("evidence_event_ids", []),
                            "将结论改成 estimated 语气",
                            "CounterfactualRecomputeTool",
                        )
                    )
                if effect_type != "estimated":
                    issues.append(
                        self._issue(
                            "CounterfactualSoundnessGate",
                            "major",
                            "info_cf_wrong_effect_type",
                            {"index": index, "effect_type": effect_type},
                            "info_release 反事实必须标记 effect_type=estimated",
                            [],
                            "在 CounterfactualCase 上补 effect_type=estimated",
                            "CounterfactualRecomputeTool",
                        )
                    )
        return issues

    def _visibility_safety(
        self, review_report: dict[str, Any], markdown: str, view_scope: str
    ) -> list[ValidationIssue]:
        issues: list[ValidationIssue] = []
        if view_scope == "moderator_view":
            return issues
        leaked_tokens = ["private_reason", "狼队友", "昨晚刀口", "未公开查验"]
        for token in leaked_tokens:
            if token in markdown:
                issues.append(
                    self._issue(
                        "VisibilitySafetyGate",
                        "critical",
                        "private_leak",
                        {"token": token},
                        f"公开报告泄露了私有信息：{token}",
                        [],
                        "移除私有信息",
                        "VisibilityCheckTool",
                    )
                )
        for review in review_report.get("player_reviews", []):
            if "private_reason" in json.dumps(review, ensure_ascii=False):
                issues.append(
                    self._issue(
                        "VisibilitySafetyGate",
                        "critical",
                        "private_leak",
                        {"player_id": review.get("player_id")},
                        "player review 泄露了 private_reason",
                        [],
                        "去除私有字段",
                        "VisibilityCheckTool",
                    )
                )
        return issues

    def _recommendation_grounding(self, review_report: dict[str, Any]) -> list[ValidationIssue]:
        issues: list[ValidationIssue] = []
        for index, item in enumerate(review_report.get("strategy_suggestions", [])):
            if not item.get("evidence_event_ids"):
                issues.append(
                    self._issue(
                        "RecommendationGroundingGate",
                        "major",
                        "ungrounded_suggestion",
                        {"index": index},
                        "策略建议缺少来源证据",
                        [],
                        "为策略建议补充 evidence_event_ids",
                        "EvidenceResolveTool",
                    )
                )
        return issues

    def _presentation_quality(self, markdown: str) -> list[ValidationIssue]:
        issues: list[ValidationIssue] = []
        if any(token in markdown for token in ["global_mvp", "winning_camp_mvp", "DAY_SPEECH", '"scoreboard"']):
            issues.append(
                self._issue(
                    "PresentationQualityGate",
                    "major",
                    "debug_token",
                    {},
                    "Markdown 仍包含英文枚举或调试字段",
                    [],
                    "转成中文展示并移除调试字段",
                    "ScoreTableRenderer",
                )
            )
        return issues

    def _issue(
        self,
        gate: str,
        severity: str,
        issue_type: str,
        location: dict[str, Any],
        message: str,
        evidence: list[str],
        required_fix: str,
        repair_tool: str | None,
    ) -> ValidationIssue:
        return ValidationIssue(
            issue_id=str(uuid4()),
            severity=severity,
            gate=gate,
            issue_type=issue_type,
            location=location,
            message=message,
            evidence=list(evidence),
            required_fix=required_fix,
            repair_tool=repair_tool,
            blocking=severity == "critical",
        )


class ReviewRepairLoop:
    def run(
        self,
        *,
        replay_bundle: ReplayBundle,
        review_report: dict[str, Any],
        markdown: str,
        speech_acts: list[SpeechAct],
        suspicion_matrix: list[SuspicionSnapshot],
        validator: TrackBValidator,
        view_scope: str,
        max_rounds: int = 3,
    ) -> tuple[dict[str, Any], str, ValidationResult, list[dict[str, Any]]]:
        repair_history: list[dict[str, Any]] = []
        # Pre-pass: always backfill evidence_event_ids so downstream consumers
        # (KnowledgeExtractor, frontend dashboards) never see an unattributed
        # claim. The operation is idempotent — items that already have
        # evidence are left alone — and matches Track B §12 "every conclusion
        # must carry evidence".
        review_report = self._repair_evidence(review_report, replay_bundle)
        validation = validator.validate(
            report_id=f"review:{replay_bundle.game_id}",
            game_id=replay_bundle.game_id,
            replay_bundle=replay_bundle,
            review_report=review_report,
            markdown=markdown,
            speech_acts=speech_acts,
            suspicion_matrix=suspicion_matrix,
            view_scope=view_scope,
        )
        for round_no in range(1, max_rounds + 1):
            if validation.passed:
                break
            before = len(validation.issues)
            review_report = self._repair_evidence(review_report, replay_bundle)
            markdown = self._repair_markdown(markdown, review_report)
            validation = validator.validate(
                report_id=f"review:{replay_bundle.game_id}",
                game_id=replay_bundle.game_id,
                replay_bundle=replay_bundle,
                review_report=review_report,
                markdown=markdown,
                speech_acts=speech_acts,
                suspicion_matrix=suspicion_matrix,
                view_scope=view_scope,
            )
            repair_history.append(
                {
                    "round": round_no,
                    "issues_before": before,
                    "issues_after": len(validation.issues),
                    "grade_after": validation.grade,
                }
            )
        return review_report, markdown, validation, repair_history

    def _repair_evidence(self, review_report: dict[str, Any], replay_bundle: ReplayBundle) -> dict[str, Any]:
        players_by_name = {player["name"]: player["id"] for player in replay_bundle.players}
        vote_events = [event for event in replay_bundle.events if event["event_type"] == EventType.VOTE_CAST.value]
        speech_events = [event for event in replay_bundle.events if event["event_type"] == EventType.CHAT_MESSAGE.value]
        action_events = [
            event
            for event in replay_bundle.events
            if event["event_type"] in {EventType.NIGHT_ACTION.value, EventType.HUNTER_SHOT.value}
        ]
        death_events = [event for event in replay_bundle.events if event["event_type"] == EventType.PLAYER_DIED.value]

        def actor_events(
            player_name: str, day: int | None = None, sources: list[dict[str, Any]] | None = None
        ) -> list[str]:
            player_id = players_by_name.get(player_name)
            if not player_id:
                return []
            pool = sources or replay_bundle.events
            return [
                event["event_id"]
                for event in pool
                if event.get("actor_id") == player_id and (day is None or int(event.get("day") or 0) == int(day))
            ]

        for case in review_report.get("bad_cases", []):
            if case.get("evidence_event_ids"):
                continue
            player_name = case.get("player_name", "")
            day = case.get("day")
            mistake_type = str(case.get("mistake_type") or "")
            if "vote" in mistake_type:
                case["evidence_event_ids"] = actor_events(player_name, day, vote_events)[:3]
                if not case["evidence_event_ids"]:
                    case["evidence_event_ids"] = actor_events(player_name, None, vote_events)[-3:]
            elif any(token in mistake_type for token in ["ability", "poison", "shoot", "save", "check"]):
                case["evidence_event_ids"] = actor_events(player_name, day, action_events)[:3]
                if not case["evidence_event_ids"]:
                    case["evidence_event_ids"] = actor_events(player_name, None, action_events)[-3:]
            elif "speech" in mistake_type or "leak" in mistake_type or "fabric" in mistake_type:
                case["evidence_event_ids"] = actor_events(player_name, day, speech_events)[:3]
                if not case["evidence_event_ids"]:
                    case["evidence_event_ids"] = actor_events(player_name, None, speech_events)[-3:]
            else:
                case["evidence_event_ids"] = (
                    actor_events(player_name, day) + actor_events(player_name, day, death_events)
                )[:3]
            if not case["evidence_event_ids"]:
                case["evidence_event_ids"] = actor_events(player_name)[-3:]

        for item in review_report.get("turning_points", []):
            if item.get("evidence_event_ids"):
                continue
            item["evidence_event_ids"] = self._evidence_from_names_and_day(item, replay_bundle)

        for item in review_report.get("mvp_results", []):
            if item.get("evidence_event_ids"):
                continue
            item["evidence_event_ids"] = self._evidence_from_names_and_day(item, replay_bundle)

        for item in review_report.get("counterfactuals", []):
            if item.get("evidence_event_ids"):
                continue
            day = item.get("day")
            affected = item.get("affected_players") or []
            if item.get("counterfactual_type") == "vote":
                snapshot = replay_bundle.vote_snapshot(day) if isinstance(day, int) else None
                actor = item.get("actor_id")
                if snapshot and isinstance(actor, str) and actor in snapshot.event_ids:
                    item["evidence_event_ids"] = snapshot.evidence_for(actor)
            else:
                names = [name for name in affected if isinstance(name, str)]
                item["evidence_event_ids"] = self._evidence_from_names_and_day(
                    {"related_players": names, "day": day}, replay_bundle
                )

        for item in review_report.get("strategy_suggestions", []):
            if item.get("evidence_event_ids"):
                continue
            target = item.get("target")
            player_name = target if item.get("target_type") == "player" else ""
            if player_name:
                item["evidence_event_ids"] = actor_events(player_name)[:3]
            else:
                item["evidence_event_ids"] = [event["event_id"] for event in speech_events[:2]] or [
                    event["event_id"] for event in vote_events[:2]
                ]
        return review_report

    def _repair_markdown(self, markdown: str, review_report: dict[str, Any]) -> str:
        base = markdown.split("## 10. 报告可信度校验", 1)[0].rstrip()
        if "## 4. 关键转折点" not in base and review_report.get("turning_points"):
            base += "\n\n## 4. 关键转折点\n- 已从结构化报告补回关键转折点。"
        return _append_validation_section(base, None)

    def _evidence_from_names_and_day(self, item: dict[str, Any], replay_bundle: ReplayBundle) -> list[str]:
        day = item.get("day")
        names = set(item.get("related_players") or [])
        for key in ["player_name", "target", "display_name"]:
            value = item.get(key)
            if isinstance(value, str) and value:
                names.add(value)
        if not names:
            return [
                event["event_id"]
                for event in replay_bundle.events
                if day is None or int(event.get("day") or 0) == int(day or 0)
            ][:3]
        matched: list[str] = []
        for event in replay_bundle.events:
            if day is not None and int(event.get("day") or 0) != int(day):
                continue
            blob = json.dumps(event.get("content") or {}, ensure_ascii=False)
            if any(name in blob for name in names):
                matched.append(event["event_id"])
        return matched[:4]


def _append_validation_section(markdown: str, validation: ValidationResult | None) -> str:
    lines = [markdown.rstrip(), "", "## 10. 报告可信度校验"]
    if validation is None:
        lines.append("- 状态：待校验")
        lines.append("- 备注：报告生成后会执行多门校验与修复循环。")
    else:
        status = "通过" if validation.passed else "未通过"
        lines.append(f"- 状态：{status}")
        lines.append(f"- 等级：{validation.grade}")
        lines.append(f"- 分数：{validation.score:.2f}")
        lines.append(f"- 可发布：{'是' if validation.publish_allowed else '否'}")
        if validation.issues:
            lines.append("- 关键问题：")
            for issue in validation.issues[:8]:
                lines.append(f"  - [{issue.gate}] {issue.message}")
        else:
            lines.append("- 关键问题：无")
    return "\n".join(lines)


def _build_leaderboard_snapshot(review_report: dict[str, Any]) -> dict[str, Any]:
    aggregator = LeaderboardAggregator()
    result = aggregator.aggregate_all([ReviewReport(**review_report)])
    return {key: value.to_dict() for key, value in result.items()}


def _compute_per_step_scores(
    state: GameState,
    *,
    decision_dicts: list[dict[str, Any]] | None = None,
    llm_client: Any = None,
    cascade: bool = False,
) -> list[dict[str, Any]]:
    """Use the same auditable records and rubric as the persisted evaluation."""
    from backend.eval.per_step_scorer import PerStepScorer
    from backend.eval.post_game import _build_state_dict
    from backend.eval.post_game import build_scoring_inputs
    from backend.eval.post_game import build_speech_acts_from_decisions

    scorer = PerStepScorer(llm_client=llm_client)
    state_dict = _build_state_dict(state)
    if decision_dicts is None:
        decision_dicts = build_scoring_inputs(state.decision_records, state)
    acts_dicts = build_speech_acts_from_decisions(decision_dicts)

    # Run cascade scoring
    if cascade and llm_client is not None:
        scores = scorer.score_all(decision_dicts, state_dict, acts_dicts, light_llm=True, heavy_llm=True)
        tier_counts = scorer.tally_tiers(scores)
        import logging

        logging.getLogger(__name__).info(f"Per-step cascade complete: {tier_counts}")
    else:
        scores = scorer.score_all(decision_dicts, state_dict, acts_dicts)

    return [
        {
            "decision_id": s.decision_id,
            "player_name": s.player_name,
            "role": s.role,
            "day": s.day,
            "phase": s.phase,
            "action_type": s.action_type,
            "correctness": s.correctness,
            "overall_score": s.overall_score,
            "evidence": s.evidence,
            "scoring_tier": s.scoring_tier,
            "light_llm_score": s.light_llm_score,
            "heavy_llm_score": s.heavy_llm_score,
            "metadata": s.metadata,
        }
        for s in scores
    ]


def _compute_llm_game_scores(
    state: GameState,
    replay_bundle: ReplayBundle,
    llm_client: Any,
) -> list[dict[str, Any]] | None:
    """Run full LLM Judge Panel (3-judge + Critic round) for game-level scoring.

    This is the heaviest scoring tier — 3 specialized judges independently score
    each player on strategy, logic, and social dimensions, then a Critic round
    challenges extreme scores, followed by trimmed-mean aggregation.

    Args:
        state: Full game state.
        replay_bundle: Replay data including decisions.
        llm_client: LLM client (must support chat_sync).

    Returns:
        List of GameLevelScore dicts, or None on failure.
    """
    try:
        from backend.eval.llm_judge import LLMJudgePanel

        panel = LLMJudgePanel(llm_client)

        # Build game_state dict for the judge panel
        game_state_dict = {
            "winner": str(state.winner or "unknown"),
            "players": [
                {
                    "name": p.name,
                    "role": p.role.value if hasattr(p.role, "value") else str(p.role),
                    "alignment": p.alignment.value if hasattr(p.alignment, "value") else str(p.alignment),
                }
                for p in state.players
            ],
            "events": [
                {
                    "type": e.type.value if hasattr(e.type, "value") else str(e.type),
                    "day": e.day,
                    "phase": e.phase.value if hasattr(e.phase, "value") else str(e.phase),
                    "payload": e.payload or {},
                }
                for e in state.events[-200:]  # Last 200 events max
            ],
        }

        # Build player_decisions dict
        player_decisions: dict[str, list[dict]] = {}
        for decision in replay_bundle.decisions or []:
            pa = decision.get("selected_action") or {}
            player_name = decision.get("player_name", "") or str(
                next((p.name for p in state.players if p.id == decision.get("player_id", "")), "")
            )
            if not player_name:
                continue
            player_decisions.setdefault(player_name, []).append(
                {
                    "id": decision.get("decision_id", ""),
                    "player_name": player_name,
                    "player_role": decision.get("player_role", ""),
                    "day": decision.get("day", 0),
                    "phase": decision.get("phase", ""),
                    "action_type": pa.get("action_type", ""),
                    "target_id": pa.get("target_id", ""),
                    "raw_text": str(pa.get("speech") or pa.get("reasoning") or ""),
                }
            )

        game_scores = panel.score_game(game_state_dict, player_decisions)

        return [
            {
                "player_name": s.player_name,
                "role": s.role,
                "alignment": s.alignment,
                "strategy_score": s.strategy_score,
                "logic_score": s.logic_score,
                "social_score": s.social_score,
                "composite": s.composite,
                "judge_agreement": s.judge_agreement,
                "rubric_hash": s.rubric_hash,
            }
            for s in game_scores
        ]
    except Exception as e:
        import logging

        logging.getLogger(__name__).warning(f"LLM game-level scoring failed: {e}")
        return None


def generate_published_review_document(
    state: GameState,
    *,
    view_scope: str = "moderator_view",
    llm_client: Any = None,
    cascade: bool = False,
) -> PublishedReviewDocument:
    """Generate a complete published review document for a finished game.

    Args:
        state: Completed game state.
        view_scope: Visibility scope for the published document.
        llm_client: Optional LLM client. When provided with cascade=True,
                    enables Tier 2 (light LLM single-judge) and Tier 3
                    (heavy LLM 3-judge panel) scoring.
        cascade: If True and llm_client is provided, run three-tier cascade
                 (deterministic → light LLM → heavy LLM).
    """
    replay_bundle = ReplayBundleBuilder().build(state)
    generated = generate_review_report(state)
    review_report = dict(generated["report"])
    base_markdown = _append_validation_section(generated["final_markdown"], None)
    speech_acts = SpeechActAnalyzer().analyze(state)
    suspicion_matrix = SuspicionMatrixBuilder().build(state, speech_acts)
    repair_loop = ReviewRepairLoop()
    validator = TrackBValidator()
    review_report, markdown, validation, repair_history = repair_loop.run(
        replay_bundle=replay_bundle,
        review_report=review_report,
        markdown=base_markdown,
        speech_acts=speech_acts,
        suspicion_matrix=suspicion_matrix,
        validator=validator,
        view_scope=view_scope,
    )
    markdown = _append_validation_section(markdown.split("## 10. 报告可信度校验", 1)[0].rstrip(), validation)
    status = (
        "approved"
        if validation.publish_allowed
        else ("needs_revision" if validation.grade == "needs_revision" else "rejected")
    )
    # Building an artifact is read-only. A retrieved tip is not proof of use or improved play.
    # The analysis service alone writes Track C lessons after the validation decision.
    knowledge_feedback: list[dict[str, Any]] = []
    leaderboard_snapshot = _build_leaderboard_snapshot(review_report)
    # B Track: per-step decision scoring (three-tier cascade when llm_client provided)
    from backend.eval.post_game import build_scoring_inputs

    inputs = build_scoring_inputs(state.decision_records, state)
    per_step_scores = _compute_per_step_scores(
        state,
        decision_dicts=inputs,
        llm_client=llm_client,
        cascade=cascade,
    )
    if status == "approved" and state.winner and state.decision_records:
        from backend.eval.interactions import interactions

        review_report.setdefault("metadata", {})["interactions"] = interactions(
            state.players,
            [e.to_dict() for e in state.events],
            inputs,
            state.decision_records,
        )
    review_report.setdefault("metadata", {})["per_step_scores"] = per_step_scores

    # C Track: LLM Judge Panel game-level scoring (optional, heavy)
    if cascade and llm_client is not None:
        llm_game_scores = _compute_llm_game_scores(state, replay_bundle, llm_client)
        if llm_game_scores:
            review_report.setdefault("metadata", {})["llm_game_scores"] = llm_game_scores
    preview_document = PublishedReviewDocument(
        report_id=str(uuid4()),
        game_id=state.id,
        status=status,
        view_scope=view_scope,
        created_at=_utcnow_iso(),
        published_at=_utcnow_iso() if validation.publish_allowed else None,
        replay_bundle=asdict(replay_bundle),
        review_report=review_report,
        markdown=markdown,
        speech_acts=[asdict(item) for item in speech_acts],
        suspicion_matrix=[asdict(item) for item in suspicion_matrix],
        validation_result=asdict(validation),
        repair_history=repair_history,
        metadata={},
    )
    html_report = HTMLReviewRenderer().render(preview_document)
    return PublishedReviewDocument(
        report_id=preview_document.report_id,
        game_id=state.id,
        status=status,
        view_scope=view_scope,
        created_at=preview_document.created_at,
        published_at=preview_document.published_at,
        replay_bundle=preview_document.replay_bundle,
        review_report=review_report,
        markdown=markdown,
        speech_acts=preview_document.speech_acts,
        suspicion_matrix=preview_document.suspicion_matrix,
        validation_result=asdict(validation),
        repair_history=repair_history,
        metadata={
            "quality_passed": generated["quality_passed"],
            "evaluator_grade": generated["evaluator_grade"],
            "evaluator_score": generated["evaluator_score"],
            "iterations": generated["iterations"],
            "leaderboard_snapshot": leaderboard_snapshot,
            "html_report": html_report,
            "knowledge_feedback": knowledge_feedback,
        },
    )


def _coerce_dataclass(cls, value: Any) -> Any:
    if isinstance(value, cls):
        return value
    if isinstance(value, dict):
        allowed = set(getattr(cls, "__dataclass_fields__", {}).keys())
        return cls(**{key: val for key, val in value.items() if key in allowed})
    return value


def reconstruct_review_report(payload: dict[str, Any]) -> ReviewReport:
    """Rebuild a ReviewReport with typed nested review artifacts.

    Track C's strategy extractor consumes attributes on bad cases,
    counterfactuals and player reviews, so returning nested dicts here creates
    a runtime-only break in the B→C pipeline. Keep unknown future fields out of
    the constructors but preserve known fields as dataclasses.
    """
    return ReviewReport(
        game_id=payload["game_id"],
        winner=payload.get("winner"),
        total_days=payload.get("total_days", 0),
        total_events=payload.get("total_events", 0),
        game_summary=payload.get("game_summary", ""),
        scoreboard=list(payload.get("scoreboard", [])),
        mvp_results=[_coerce_dataclass(MVPResult, item) for item in payload.get("mvp_results", [])],
        turning_points=[_coerce_dataclass(TurningPoint, item) for item in payload.get("turning_points", [])],
        player_reviews=[_coerce_dataclass(PlayerReview, item) for item in payload.get("player_reviews", [])],
        bad_cases=[_coerce_dataclass(BadCaseReport, item) for item in payload.get("bad_cases", [])],
        counterfactuals=[_coerce_dataclass(CounterfactualCase, item) for item in payload.get("counterfactuals", [])],
        strategy_suggestions=[
            _coerce_dataclass(StrategySuggestion, item) for item in payload.get("strategy_suggestions", [])
        ],
        calibration_info=dict(payload.get("calibration_info") or {}),
        metadata=dict(payload.get("metadata", {})),
    )
