from __future__ import annotations

from typing import Any

from backend.db.database import SessionLocal
from backend.db.database import init_db
from backend.db.models import Game
from backend.db.models import KnowledgeUsageFeedback
from backend.db.models import Player
from backend.db.models import StrategyKnowledgeDoc
from backend.infrastructure.persistence.common import _WOLF_ROLES
from backend.infrastructure.persistence.common import _clean


def _wins_for_player(role: str, alignment_or_winner_guess: str, winner: str | None) -> bool:
    """Decide whether a single player won given the game winner and their role.

    Track-C tournament rows store winner as 'wolf' / 'village' / None; we infer
    alignment from _WOLF_ROLES rather than the absent alignment column.
    """
    if winner == "wolf" and role in _WOLF_ROLES:
        return True
    if winner == "village" and role not in _WOLF_ROLES:
        return True
    return False


def get_role_model_leaderboard(
    *,
    limit_games: int = 500,
    llm_only: bool = True,
    since_iso: str | None = None,
    game_ids: list[str] | None = None,
) -> dict[str, Any]:
    """Cross-matrix leaderboard: (agent_label, role) -> {games, wins, win_rate}.

    agent_label is the joint of (agent_type, model_name) so heuristic vs. LLM
    and individual model contributions stay separable. Designed so the answer
    survives multi-tenant DB contention: pass either `llm_only=True` (keeps only
    games where every seat ran an LLM agent) or an explicit `game_ids` set to
    pin the analysis to a specific batch — both are safer than time-based
    cutoffs alone.

    Returns:
      {
        "sample": {"games": N, "since_iso": ..., "llm_only": bool},
        "agents": [
          {
            "agent_label": "llm/deepseek-v4-pro[1m]",
            "agent_type": "llm",
            "model_name": "deepseek-v4-pro[1m]",
            "games": N, "wins": K, "win_rate": K/N,
            "by_role": {
                "Werewolf": {"games": n, "wins": k, "win_rate": ...},
                ...
            },
          }, ...
        ],
        "matrix": {
          "<agent_label>": {
              "<role>": {"games": n, "wins": k, "win_rate": ...},
              ...
          }, ...
        },
      }
    """
    init_db()
    db = SessionLocal()
    try:
        query = db.query(Game).filter(Game.status == "finished")
        if since_iso:
            query = query.filter(Game.finished_at >= since_iso)
        if game_ids:
            query = query.filter(Game.id.in_(game_ids))
        games = query.order_by(Game.finished_at.desc().nullslast(), Game.created_at.desc()).limit(limit_games).all()
        winner_by_game = {g.id: g.winner for g in games}

        if not games:
            return {
                "sample": {"games": 0, "since_iso": since_iso, "llm_only": llm_only},
                "agents": [],
                "matrix": {},
            }

        all_players = db.query(Player).filter(Player.game_id.in_([g.id for g in games])).all()
        # llm_only filter: drop any game that has at least one non-LLM seat.
        if llm_only:
            non_llm_game_ids: set[str] = set()
            for p in all_players:
                if (p.agent_type or "").lower() != "llm":
                    non_llm_game_ids.add(p.game_id)
            kept_games = [g for g in games if g.id not in non_llm_game_ids]
            kept_game_id_set = {g.id for g in kept_games}
            all_players = [p for p in all_players if p.game_id in kept_game_id_set]
            games = kept_games

        matrix: dict[str, dict[str, dict[str, int | float]]] = {}
        for p in all_players:
            model = p.model_name or ""
            agent_type = (p.agent_type or "unknown").lower()
            agent_label = f"{agent_type}/{model}" if model else agent_type
            role = p.role or "Unknown"
            winner = winner_by_game.get(p.game_id)
            won = _wins_for_player(role, "", winner)
            label_buckets = matrix.setdefault(agent_label, {})
            bucket = label_buckets.setdefault(role, {"games": 0, "wins": 0})
            bucket["games"] = int(bucket["games"]) + 1
            bucket["wins"] = int(bucket["wins"]) + (1 if won else 0)

        agents_summary: list[dict[str, Any]] = []
        for agent_label, role_buckets in matrix.items():
            total_games = sum(int(b["games"]) for b in role_buckets.values())
            total_wins = sum(int(b["wins"]) for b in role_buckets.values())
            for _role, bucket in role_buckets.items():
                games_n = int(bucket["games"])
                bucket["win_rate"] = round(int(bucket["wins"]) / games_n, 4) if games_n else 0.0
            parts = agent_label.split("/", 1)
            agent_type_only = parts[0]
            model_only = parts[1] if len(parts) > 1 else ""
            agents_summary.append(
                {
                    "agent_label": agent_label,
                    "agent_type": agent_type_only,
                    "model_name": model_only,
                    "games": total_games,
                    "wins": total_wins,
                    "win_rate": round(total_wins / total_games, 4) if total_games else 0.0,
                    "by_role": role_buckets,
                }
            )
        agents_summary.sort(key=lambda a: (-a["games"], -a["win_rate"]))

        return _clean(
            {
                "sample": {
                    "games": len(games),
                    "since_iso": since_iso,
                    "llm_only": llm_only,
                },
                "agents": agents_summary,
                "matrix": matrix,
            }
        )
    finally:
        db.close()


def get_strategy_attribution(
    *,
    limit_games: int = 500,
    llm_only: bool = True,
    since_iso: str | None = None,
    game_ids: list[str] | None = None,
    top_k: int = 20,
) -> dict[str, Any]:
    """Strategy attribution: which knowledge docs got retrieved during games,
    and what their hit/helpful/unhelpful counts look like from the
    knowledge_usage_feedback table joined with the same game subset used by
    the role/model leaderboard.

    Returns:
      {
        "sample": {"games": N},
        "docs_used_total": int,
        "by_doc": [
          {"doc_id": ..., "role": ..., "phase": ...,
           "usage_count": int, "helpful": int, "unhelpful": int,
           "helpful_ratio": float, "quality_score": float, "status": ...}
        ],
        "by_role_phase": {"<role>:<phase>": int},
      }
    """
    init_db()
    db = SessionLocal()
    try:
        query = db.query(Game).filter(Game.status == "finished")
        if since_iso:
            query = query.filter(Game.finished_at >= since_iso)
        if game_ids:
            query = query.filter(Game.id.in_(game_ids))
        games = query.order_by(Game.finished_at.desc().nullslast(), Game.created_at.desc()).limit(limit_games).all()
        if not games:
            return {
                "sample": {"games": 0},
                "docs_used_total": 0,
                "by_doc": [],
                "by_role_phase": {},
            }
        game_id_set = {g.id for g in games}

        if llm_only:
            all_players = db.query(Player).filter(Player.game_id.in_(list(game_id_set))).all()
            non_llm = {p.game_id for p in all_players if (p.agent_type or "").lower() != "llm"}
            game_id_set -= non_llm

        if not game_id_set:
            return {
                "sample": {"games": 0},
                "docs_used_total": 0,
                "by_doc": [],
                "by_role_phase": {},
            }

        feedback_rows = (
            db.query(KnowledgeUsageFeedback).filter(KnowledgeUsageFeedback.game_id.in_(list(game_id_set))).all()
        )

        # Player.role lookup for the by_role_phase histogram (player_role isn't
        # a column on KnowledgeUsageFeedback, so we join via player_id).
        player_role_map: dict[str, str] = {}
        if feedback_rows:
            player_ids = {row.player_id for row in feedback_rows if row.player_id}
            if player_ids:
                for pid, role in db.query(Player.id, Player.role).filter(Player.id.in_(list(player_ids))).all():
                    player_role_map[pid] = role or "unknown"

        usage_by_doc: dict[str, dict[str, Any]] = {}
        by_role_phase: dict[str, int] = {}
        for row in feedback_rows:
            entry = usage_by_doc.setdefault(
                row.knowledge_doc_id,
                {
                    "doc_id": row.knowledge_doc_id,
                    "usage_count": 0,
                    "helpful": 0,
                    "unhelpful": 0,
                },
            )
            entry["usage_count"] += 1
            if row.helpful is True:
                entry["helpful"] += 1
            elif row.helpful is False:
                entry["unhelpful"] += 1
            role_key = player_role_map.get(row.player_id, "unknown")
            phase_key = (row.extra_metadata or {}).get("phase") if isinstance(row.extra_metadata, dict) else "unknown"
            role_phase_key = f"{role_key}:{phase_key or 'unknown'}"
            by_role_phase[role_phase_key] = by_role_phase.get(role_phase_key, 0) + 1

        if usage_by_doc:
            doc_rows = (
                db.query(StrategyKnowledgeDoc).filter(StrategyKnowledgeDoc.id.in_(list(usage_by_doc.keys()))).all()
            )
            doc_meta = {d.id: d for d in doc_rows}
        else:
            doc_meta = {}

        by_doc: list[dict[str, Any]] = []
        for doc_id, entry in usage_by_doc.items():
            doc_row = doc_meta.get(doc_id)
            usage = int(entry["usage_count"])
            helpful = int(entry["helpful"])
            unhelpful = int(entry["unhelpful"])
            helpful_ratio = round(helpful / usage, 4) if usage else 0.0
            by_doc.append(
                {
                    "doc_id": doc_id,
                    "role": doc_row.role if doc_row else None,
                    "phase": doc_row.phase if doc_row else None,
                    "doc_type": doc_row.doc_type if doc_row else None,
                    "status": doc_row.status if doc_row else None,
                    "quality_score": float(doc_row.quality_score or 0.0) if doc_row else 0.0,
                    "usage_count": usage,
                    "helpful": helpful,
                    "unhelpful": unhelpful,
                    "helpful_ratio": helpful_ratio,
                }
            )
        by_doc.sort(key=lambda r: (-r["usage_count"], -r["helpful_ratio"]))
        by_doc = by_doc[:top_k]

        return _clean(
            {
                "sample": {"games": len(game_id_set)},
                "docs_used_total": len(usage_by_doc),
                "by_doc": by_doc,
                "by_role_phase": by_role_phase,
            }
        )
    finally:
        db.close()


# ---------------------------------------------------------------------------
# DecisionTrace coverage tracking (v2 §G2 / §G10)
# ---------------------------------------------------------------------------
