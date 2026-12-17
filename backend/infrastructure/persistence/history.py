from __future__ import annotations

from backend.db.database import SessionLocal
from backend.db.database import init_db
from backend.db.models import AgentDecision
from backend.db.models import Evaluation
from backend.db.models import Game
from backend.db.models import GameRoom
from backend.db.models import GameSnapshot
from backend.db.models import LeaderboardEntry
from backend.db.models import MatchJob
from backend.db.models import PublishedReview
from backend.db.models import ReviewReport
from backend.db.models import Vote
from backend.eval.review import LeaderboardAggregator
from backend.eval.track_b import reconstruct_review_report
from backend.infrastructure.persistence.common import _clean
from backend.infrastructure.persistence.match_state import _seat_of
from backend.infrastructure.persistence.match_state import _speech_tag


def get_game(game_id: str) -> dict | None:
    db = SessionLocal()
    try:
        game = db.query(Game).filter(Game.id == game_id).first()
        if not game:
            return None
        return {
            "id": game.id,
            "status": game.status,
            "current_day": game.current_day,
            "current_phase": game.current_phase,
            "winner": game.winner,
            "seed": game.seed,
            "created_at": game.created_at.isoformat() if game.created_at else None,
            "players": [
                {
                    "id": p.id,
                    "seat_no": p.seat_no,
                    "name": p.name,
                    "role": p.role,
                    "is_alive": p.is_alive,
                    "agent_type": p.agent_type,
                }
                for p in game.players
            ],
            "events": [
                {
                    "id": e.id,
                    "day": e.day,
                    "phase": e.phase,
                    "event_type": e.event_type,
                    "actor_id": e.actor_id,
                    "visibility": e.visibility,
                    "content": e.content,
                }
                for e in game.events
            ],
        }
    finally:
        db.close()


def list_games(limit: int = 20, *, owner_id: str) -> list[dict]:
    db = SessionLocal()
    try:
        games = (
            db.query(Game)
            .join(MatchJob, MatchJob.game_id == Game.id)
            .join(GameRoom, MatchJob.room_id == GameRoom.id)
            .filter(GameRoom.owner_id == owner_id)
            .order_by(Game.created_at.desc())
            .limit(limit)
            .all()
        )
        results = []
        for g in games:
            players = [
                {"name": p.name, "role": p.role, "is_alive": p.is_alive, "seat_no": p.seat_no} for p in g.players
            ]
            results.append(
                {
                    "id": g.id,
                    "status": g.status,
                    "winner": g.winner,
                    "current_day": g.current_day,
                    "seed": g.seed,
                    "created_at": g.created_at.isoformat() if g.created_at else None,
                    "player_count": len(players),
                    "players": players,
                }
            )
        return results
    finally:
        db.close()


def get_game_summary(game_id: str) -> dict | None:
    """Lightweight summary for frontend display."""
    db = SessionLocal()
    try:
        game = db.query(Game).filter(Game.id == game_id).first()
        if not game:
            return None
        speeches = [
            {
                "day": e.day,
                "phase": e.phase,
                "ts": float(e.ts or 0.0),
                "speaker": (e.content or {}).get("actor_name", ""),
                "speaker_seat": _seat_of(game.players, (e.content or {}).get("actor_id")),
                "text": _clean(str((e.content or {}).get("speech", "")))[:400],
                "tag": _speech_tag(e.content or {}),
            }
            for e in sorted(game.events, key=lambda x: (x.seq or 0, x.created_at))
            if e.event_type == "CHAT_MESSAGE"
        ]
        votes = [
            {
                "day": e.day,
                "ts": float(e.ts or 0.0),
                "voter": (e.content or {}).get("voter_name", ""),
                "voter_seat": _seat_of(game.players, (e.content or {}).get("voter_id")),
                "target": (e.content or {}).get("target_name", ""),
                "target_seat": _seat_of(game.players, (e.content or {}).get("target_id")),
            }
            for e in sorted(game.events, key=lambda x: (x.seq or 0, x.created_at))
            if e.event_type == "VOTE_CAST"
        ]
        deaths = [
            {
                "day": e.day,
                "ts": float(e.ts or 0.0),
                "player": (e.content or {}).get("player_name", ""),
                "player_seat": _seat_of(game.players, (e.content or {}).get("player_id")),
                "reason": (e.content or {}).get("reason", ""),
            }
            for e in sorted(game.events, key=lambda x: (x.seq or 0, x.created_at))
            if e.event_type == "PLAYER_DIED"
        ]
        decision_count = db.query(AgentDecision).filter(AgentDecision.game_id == game_id).count()
        return _clean(
            {
                "id": game.id,
                "status": game.status,
                "winner": game.winner,
                "day": game.current_day,
                "seed": game.seed,
                "players": [
                    {
                        "name": p.name,
                        "role": p.role,
                        "alive": p.is_alive,
                        "seat": p.seat_no,
                        "is_ai": p.is_ai,
                        "death_day": p.death_day,
                        "death_reason": p.death_reason,
                    }
                    for p in sorted(game.players, key=lambda x: x.seat_no)
                ],
                "speeches": speeches,
                "votes": votes,
                "deaths": deaths,
                "decision_count": decision_count,
                "event_count": len(game.events),
                "created_at": game.created_at.isoformat() if game.created_at else None,
                "finished_at": game.finished_at.isoformat() if game.finished_at else None,
            }
        )
    finally:
        db.close()


# ---------------------------------------------------------------------------
# Track B / C accessors — used by the reserved endpoints in backend/app.py.
# Implementations are intentionally lightweight; the heavy reviewer/evolution
# logic will live in dedicated modules under backend/eval/ once those tracks
# are picked up.
# ---------------------------------------------------------------------------


def get_replay(game_id: str, *, show_private: bool = False) -> dict | None:
    """Return the data the frontend replay UI needs to walk a finished game."""
    db = SessionLocal()
    try:
        game = db.query(Game).filter(Game.id == game_id).first()
        if game is None:
            return None
        snapshot = (
            db.query(GameSnapshot).filter(GameSnapshot.game_id == game_id).order_by(GameSnapshot.seq.desc()).first()
        )
        sorted_events = sorted(game.events, key=lambda x: (x.seq or 0, x.created_at))
        events = [
            {
                "id": e.id,
                "seq": e.seq,
                "ts": e.ts,
                "day": e.day,
                "phase": e.phase,
                "type": e.event_type,
                "actor_id": e.actor_id,
                "target_id": e.target_id,
                "visibility": e.visibility,
                "content": e.content,
            }
            for e in sorted_events
            if show_private or e.visibility == "public"
        ]
        timeline = [
            {
                "seq": event["seq"],
                "ts": event["ts"],
                "day": event["day"],
                "phase": event["phase"],
                "type": event["type"],
                "actor_id": event["actor_id"],
                "target_id": event["target_id"],
                "visibility": event["visibility"],
                "content": event["content"],
            }
            for event in events
        ]
        phase_transitions = [
            {
                "seq": event["seq"],
                "ts": event["ts"],
                "day": event["day"],
                "phase": event["phase"],
                "to_phase": (event.get("content") or {}).get("phase") or event["phase"],
            }
            for event in events
            if event["type"] == "PHASE_CHANGED"
        ]
        decisions = (
            db.query(AgentDecision)
            .filter(AgentDecision.game_id == game_id)
            .order_by(AgentDecision.day, AgentDecision.created_at)
            .all()
        )
        snapshots = [
            {
                "day": row.day,
                "phase": row.phase,
                "state": row.truth_state if show_private else row.public_state,
                "created_at": row.created_at.isoformat() if row.created_at else None,
            }
            for row in db.query(GameSnapshot)
            .filter(GameSnapshot.game_id == game_id)
            .order_by(GameSnapshot.day, GameSnapshot.phase, GameSnapshot.created_at)
            .all()
        ]
        votes = [
            {
                "day": row.day,
                "voter_id": row.voter_id,
                "target_id": row.target_id,
                "is_valid": row.is_valid,
                "created_at": row.created_at.isoformat() if row.created_at else None,
            }
            for row in db.query(Vote).filter(Vote.game_id == game_id).order_by(Vote.day, Vote.created_at).all()
        ]
        return _clean(
            {
                "id": game.id,
                "winner": game.winner,
                "day": game.current_day,
                "phase": game.current_phase,
                "players": [
                    {
                        "id": p.id,
                        "name": p.name,
                        "seat": p.seat_no,
                        "role": p.role,
                        "is_alive": p.is_alive,
                        "is_ai": p.is_ai,
                        "agent_type": p.agent_type,
                        "death_day": p.death_day,
                        "death_reason": p.death_reason,
                    }
                    for p in sorted(game.players, key=lambda x: x.seat_no)
                ],
                "snapshot": (snapshot.truth_state if show_private else snapshot.public_state) if snapshot else None,
                "snapshots": snapshots,
                "events": events,
                "timeline": timeline,
                "phase_transitions": phase_transitions,
                "votes": votes,
                "decisions": [
                    {
                        "id": d.id,
                        "player_id": d.player_id,
                        "day": d.day,
                        "phase": d.phase,
                        "parsed_action": d.parsed_action,
                        "raw_output": d.raw_output[:400] if d.raw_output else "",
                        "is_valid": d.is_valid,
                        "latency_ms": d.latency_ms,
                    }
                    for d in decisions
                ],
            }
        )
    finally:
        db.close()


def get_game_metrics(game_id: str) -> dict | None:
    """Return Track B metrics for one game.

    Prefer the rich published review artifact when available; otherwise fall
    back to the lightweight Evaluation rows used by the earlier MVP.
    """
    db = SessionLocal()
    try:
        init_db()
        game = db.query(Game).filter(Game.id == game_id).first()
        if game is None:
            return None
        review = db.query(PublishedReview).filter(PublishedReview.game_id == game_id).first()
        if review is not None:
            payload = review.report_json or {}
            return _clean(
                {
                    "game_id": game_id,
                    "winner": game.winner,
                    "score_version": (payload.get("calibration_info") or {}).get("score_version"),
                    "scoreboard": payload.get("scoreboard", []),
                    "player_scores": payload.get("metadata", {}).get("player_scores", []),
                    "speech_acts": review.speech_acts or [],
                    "suspicion_matrix": review.suspicion_matrix or [],
                    "validation": review.validation_result or {},
                }
            )
        rows = db.query(Evaluation).filter(Evaluation.game_id == game_id).all()
        grouped: dict[str, list[dict]] = {}
        for row in rows:
            grouped.setdefault(row.player_id or "_global", []).append(
                {
                    "metric": row.metric_name,
                    "value": row.metric_value,
                    "comment": row.comment,
                }
            )
        return {"game_id": game_id, "winner": game.winner, "metrics": grouped}
    finally:
        db.close()


def get_leaderboard(*, role: str | None = None, limit: int = 20) -> list[dict]:
    db = SessionLocal()
    try:
        init_db()
        review_sample_limit = max(100, min(max(1, limit) * 5, 1000))
        approved = (
            db.query(PublishedReview)
            .filter(PublishedReview.publish_allowed.is_(True))
            .order_by(PublishedReview.published_at.desc(), PublishedReview.created_at.desc())
            .limit(review_sample_limit)
            .all()
        )
        if approved:
            reports = [reconstruct_review_report(row.report_json or {}) for row in approved if row.report_json]
            aggregated = LeaderboardAggregator().aggregate_all(reports)
            payload = {key: value.to_dict() for key, value in aggregated.items()}
            if role:
                payload["role"]["entries"] = [
                    entry
                    for entry in payload["role"]["entries"]
                    if entry["display_name"] == role or entry["key"] == role
                ][:limit]
            else:
                for key in payload:
                    payload[key]["entries"] = payload[key]["entries"][:limit]
            return _clean(payload)

        query = db.query(LeaderboardEntry)
        if role:
            query = query.filter(LeaderboardEntry.role == role)
        rows = query.order_by(LeaderboardEntry.win_rate.desc(), LeaderboardEntry.games_played.desc()).limit(limit).all()
        return _clean(
            {
                "legacy": [
                    {
                        "id": r.id,
                        "agent_version_id": r.agent_version_id,
                        "name": r.name,
                        "role": r.role,
                        "games_played": r.games_played,
                        "wins": r.wins,
                        "losses": r.losses,
                        "win_rate": round(r.win_rate or 0.0, 4),
                        "kpi": {
                            "speech_quality": r.kpi_speech_quality,
                            "vote_accuracy": r.kpi_vote_accuracy,
                            "skill_efficiency": r.kpi_skill_efficiency,
                            "survival_value": r.kpi_survival_value,
                        },
                        "updated_at": r.updated_at.isoformat() if r.updated_at else None,
                    }
                    for r in rows
                ]
            }
        )
    finally:
        db.close()


def get_review_reports(game_id: str) -> dict | None:
    db = SessionLocal()
    try:
        init_db()
        published = db.query(PublishedReview).filter(PublishedReview.game_id == game_id).first()
        if published is not None:
            return _clean(
                {
                    "report_id": published.id,
                    "game_id": published.game_id,
                    "status": published.status,
                    "view_scope": published.view_scope,
                    "grade": published.grade,
                    "score": published.score,
                    "publish_allowed": published.publish_allowed,
                    "review_report": published.report_json or {},
                    "markdown": published.markdown,
                    "validation_result": published.validation_result or {},
                    "replay_bundle": published.replay_bundle or {},
                    "speech_acts": published.speech_acts or [],
                    "suspicion_matrix": published.suspicion_matrix or [],
                    "repair_history": published.repair_history or [],
                    "metadata": published.extra_metadata or {},
                    "html_report": (published.extra_metadata or {}).get("html_report"),
                    "created_at": published.created_at.isoformat() if published.created_at else None,
                    "published_at": published.published_at.isoformat() if published.published_at else None,
                }
            )
        rows = (
            db.query(ReviewReport)
            .filter(ReviewReport.game_id == game_id)
            .order_by(ReviewReport.day, ReviewReport.created_at)
            .all()
        )
        return {
            "status": "approved" if rows else "missing",
            "game_id": game_id,
            "publish_allowed": bool(rows),
            "legacy": [
                {
                    "id": r.id,
                    "player_id": r.player_id,
                    "severity": r.severity,
                    "day": r.day,
                    "phase": r.phase,
                    "title": r.title,
                    "summary": r.summary,
                    "counterfactual": r.counterfactual,
                    "suggestion": r.suggestion,
                    "metrics": r.metrics,
                    "created_at": r.created_at.isoformat() if r.created_at else None,
                }
                for r in rows
            ],
        }
    finally:
        db.close()


def get_review_html(game_id: str) -> str | None:
    payload = get_review_reports(game_id)
    if not payload:
        return None
    html_report = payload.get("html_report")
    if isinstance(html_report, str) and html_report:
        return html_report
    return None


def get_review_markdown(game_id: str) -> str | None:
    """Return the published markdown report for a game, or None when only the
    legacy per-bad-case rows exist (no PublishedReview)."""
    payload = get_review_reports(game_id)
    if not payload:
        return None
    markdown = payload.get("markdown")
    if isinstance(markdown, str) and markdown.strip():
        return markdown
    return None
