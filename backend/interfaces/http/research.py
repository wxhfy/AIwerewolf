from __future__ import annotations

import json
from typing import Any
from typing import Dict
from typing import Optional

from fastapi import APIRouter
from fastapi import HTTPException

router = APIRouter(tags=["research"])


@router.get("/api/agents")
def list_agent_versions():
    """List registered agent versions (Track C)."""
    from backend.infrastructure.persistence.evolution import list_agent_versions

    return list_agent_versions()


@router.post("/api/agents")
def register_agent_version(payload: Dict[str, Any]):
    """Register a new agent version (Track C).

    Body: {name, agent_type, model_name, prompt_version, config, parent_version_id, notes}
    """
    from backend.infrastructure.persistence.evolution import register_agent_version

    try:
        record = register_agent_version(payload)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return record


@router.get("/api/evolution")
def list_evolution_rounds(limit: int = 20):
    """List the self-evolution iteration log (Track C)."""
    from backend.infrastructure.persistence.evolution import list_evolution_rounds

    return list_evolution_rounds(limit=limit)


@router.get("/api/evolution/dashboard")
def evolution_dashboard():
    from backend.infrastructure.persistence.evolution import get_evolution_dashboard

    return get_evolution_dashboard()


@router.get("/api/eval/role-scores")
def eval_role_scores(role: Optional[str] = None):
    """Score-discrimination experiment results (Phase D/F output).

    Reads ``data/experiment/discrimination_summary.json`` (written by
    ``scripts/analyze_score_distributions.py``) plus raw per-game JSONs in
    the same directory. If the summary file isn't present yet (e.g. dry-run
    still in progress), returns ``{"available": false, ...}`` with partial
    raw counts so the dashboard can show "running" state.
    """
    from pathlib import Path

    experiment_dir = Path(__file__).resolve().parents[3] / "data" / "experiment"
    summary_path = experiment_dir / "discrimination_summary.json"
    raw_files = sorted(experiment_dir.glob("role_*_*_seed_*.json")) if experiment_dir.exists() else []

    per_role_counts: dict[str, dict[str, int]] = {}
    raw_records: list[dict] = []
    for path in raw_files:
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            continue
        meta = payload.get("experiment_meta") or {}
        rname = meta.get("role")
        variant = meta.get("variant")
        if not rname or not variant:
            continue
        if role and rname != role:
            continue
        per_role_counts.setdefault(rname, {}).setdefault(variant, 0)
        per_role_counts[rname][variant] += 1
        if payload.get("publish_allowed"):
            raw_records.append(
                {
                    "role": rname,
                    "variant": variant,
                    "seed": meta.get("seed"),
                    "game_id": payload.get("game_id"),
                    "adjusted_final_score": payload.get("target_role_avg_adjusted_final_score"),
                    "role_task_score": payload.get("target_role_avg_role_task_score"),
                    "mistakes": payload.get("target_role_total_mistakes", 0),
                    "fallback": payload.get("fallback_decision_count", 0),
                    "winner": payload.get("winner"),
                }
            )

    if summary_path.exists():
        try:
            summary = json.loads(summary_path.read_text(encoding="utf-8"))
        except Exception:
            summary = None
    else:
        summary = None

    if role and summary:
        summary = dict(summary)
        summary["per_role"] = [r for r in summary.get("per_role", []) if r.get("role") == role]

    return {
        "available": summary is not None,
        "summary": summary,
        "raw_counts": per_role_counts,
        "raw_records": raw_records,
        "total_records": len(raw_records),
    }


@router.post("/api/evolution/cycle")
def run_evolution_cycle(payload: Optional[Dict[str, Any]] = None):
    from backend.eval.evolution import InvalidHoldout
    from backend.eval.evolution import TournamentRunner
    from backend.infrastructure.persistence.evolution import run_evolution_cycle

    body = payload or {}
    report_ids = body.get("report_ids")
    seeds = body.get("seeds")
    if seeds is not None and not isinstance(seeds, list):
        raise HTTPException(status_code=422, detail="seeds must be an array of integers")
    try:
        seeds = TournamentRunner.validate_seeds(seeds)
        limit = TournamentRunner.validate_shadow_limit(body.get("shadow_decisions", 0))
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    try:
        return run_evolution_cycle(
            report_ids=list(report_ids) if isinstance(report_ids, list) else None,
            seeds=seeds,
            shadow_decisions=limit,
        )
    except InvalidHoldout as error:
        raise HTTPException(status_code=422, detail=str(error)) from error


@router.post("/api/evolution/dream")
def run_track_c_dream_job(payload: Optional[Dict[str, Any]] = None):
    from backend.infrastructure.persistence.strategy import run_dream_job

    body = payload or {}
    report_ids = body.get("report_ids")
    from_version = str(body.get("from_version") or "v1")
    return run_dream_job(list(report_ids) if isinstance(report_ids, list) else None, from_version=from_version)


@router.get("/api/strategy/knowledge")
def list_strategy_knowledge(
    role: Optional[str] = None, phase: Optional[str] = None, status: Optional[str] = None, limit: int = 100
):
    from backend.infrastructure.persistence.strategy import list_strategy_knowledge

    return list_strategy_knowledge(role=role, phase=phase, status=status, limit=limit)


@router.post("/api/strategy/knowledge/extract/{game_id}")
def extract_strategy_knowledge(game_id: str):
    from backend.infrastructure.persistence.strategy import extract_strategy_knowledge_from_game

    return extract_strategy_knowledge_from_game(game_id)


@router.post("/api/strategy/knowledge/{doc_id}/deprecate")
def deprecate_strategy_knowledge(doc_id: str, payload: Optional[Dict[str, Any]] = None):
    from backend.infrastructure.persistence.strategy import deprecate_strategy_knowledge

    try:
        return deprecate_strategy_knowledge(doc_id, reason=str((payload or {}).get("reason") or "manual"))
    except KeyError:
        raise HTTPException(status_code=404, detail="Knowledge doc not found")


@router.get("/api/strategy/cards")
def list_strategy_cards(role: Optional[str] = None):
    from backend.infrastructure.persistence.strategy import list_role_strategy_cards

    return list_role_strategy_cards(role=role)


@router.post("/api/strategy/patches/{patch_id}/apply")
def apply_strategy_patch(patch_id: str):
    from backend.infrastructure.persistence.strategy import apply_strategy_patch

    try:
        return apply_strategy_patch(patch_id)
    except KeyError:
        raise HTTPException(status_code=404, detail="Strategy patch not found")
