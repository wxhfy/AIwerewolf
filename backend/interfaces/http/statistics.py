from __future__ import annotations

from typing import Optional

from fastapi import APIRouter
from fastapi import HTTPException

router = APIRouter(tags=["statistics"])


@router.get("/api/games/{game_id}/metrics")
def game_metrics(game_id: str):
    """Per-game multi-dimensional metrics (Track B). One row per (player, metric)."""
    from backend.infrastructure.persistence.history import get_game_metrics

    metrics = get_game_metrics(game_id)
    if metrics is None:
        raise HTTPException(status_code=404, detail="Game not found")
    return metrics


@router.get("/api/games/{game_id}/runtime_metrics")
def game_runtime_metrics(game_id: str):
    """Per-game runtime metrics: LLM latency, tokens, speech length, decision validity.

    Stable JSON schema usable by future dashboard clients without null-checks.
    """
    from backend.infrastructure.persistence.runtime_metrics import get_runtime_metrics

    metrics = get_runtime_metrics(game_id)
    if metrics is None:
        raise HTTPException(status_code=404, detail="Game not found")
    return metrics


@router.get("/api/metrics/aggregate")
def metrics_aggregate(limit_games: int = 200):
    """Cross-game aggregate metrics for Track B/C visualization.

    Returns a stable schema covering game outcomes, runtime cost, win rate by
    role / agent_type, Track B review status distribution, and Track C
    strategy/patch/tournament summary.
    """
    from backend.infrastructure.persistence.runtime_metrics import get_aggregate_metrics

    return get_aggregate_metrics(limit_games=max(1, min(limit_games, 5000)))


@router.get("/api/leaderboard")
def leaderboard(role: Optional[str] = None, limit: int = 20):
    """Aggregated leaderboard rows (Track B). Filter by role if provided."""
    from backend.infrastructure.persistence.history import get_leaderboard

    return get_leaderboard(role=role, limit=limit)


@router.get("/api/leaderboard/role_matrix")
def leaderboard_role_matrix(
    limit_games: int = 500,
    llm_only: bool = True,
    since_iso: Optional[str] = None,
):
    """Per-(agent, role) win-rate matrix.

    Filters to all-LLM games by default so heuristic AB-tournament noise from
    other tenants doesn't enter the table. `since_iso` further constrains the
    sample to games finished after a wall-clock cutoff (ISO-8601 UTC).
    Diagnostics use the same time window but include model seats with fallback
    decisions regardless of llm_only. Their camp wins count distinct games.
    """
    from backend.infrastructure.persistence.leaderboards import get_role_model_leaderboard

    return get_role_model_leaderboard(
        limit_games=max(1, min(limit_games, 5000)),
        llm_only=llm_only,
        since_iso=since_iso,
    )


@router.get("/api/strategy/attribution")
def strategy_attribution(
    limit_games: int = 500,
    llm_only: bool = True,
    since_iso: Optional[str] = None,
    top_k: int = 20,
):
    """Which strategy knowledge docs got retrieved & whether they helped.

    Hits the knowledge_usage_feedback table; useful for Track C verification
    (active docs with usage_count==0 are clear signals of broken retrieval).
    """
    from backend.infrastructure.persistence.leaderboards import get_strategy_attribution

    return get_strategy_attribution(
        limit_games=max(1, min(limit_games, 5000)),
        llm_only=llm_only,
        since_iso=since_iso,
        top_k=max(1, min(top_k, 200)),
    )
