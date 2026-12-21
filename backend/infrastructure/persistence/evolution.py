from __future__ import annotations

import json
from dataclasses import asdict
from typing import Any

from sqlalchemy import func as sa_func

from backend.db.database import SessionLocal
from backend.db.database import init_db
from backend.db.models import AgentVersion
from backend.db.models import EvolutionRound
from backend.db.models import EvolutionTournament
from backend.db.models import Game
from backend.db.models import PublishedReview
from backend.db.models import RoleStrategyCard
from backend.db.models import StrategyKnowledgeDoc
from backend.db.models import StrategyPatch
from backend.eval.evolution import StrategyPatch as StrategyPatchData
from backend.eval.evolution import build_acceptance_step_metric
from backend.infrastructure.persistence.acceptance import _build_bc_acceptance_audit_from_db
from backend.infrastructure.persistence.common import _clean
from backend.infrastructure.persistence.common import _now
from backend.infrastructure.persistence.knowledge import _knowledge_row_to_dict
from backend.infrastructure.persistence.match_state import _ensure_agent_version
from backend.infrastructure.persistence.strategy import _role_card_to_dict
from backend.infrastructure.persistence.strategy import run_dream_job


def run_evolution_cycle(
    report_ids: list[str] | None = None, *, seeds: list[int] | None = None, shadow_decisions: int = 0
) -> dict[str, Any]:
    from backend.eval.evolution import PatchOperation
    from backend.eval.evolution import TournamentRunner
    from backend.eval.evolution import VersionManager

    runner = TournamentRunner(shadow_decisions=shadow_decisions)
    seeds = TournamentRunner.validate_seeds(seeds)
    init_db()
    dream = run_dream_job(report_ids, from_version="v1", evaluation_seeds=seeds)
    manager = VersionManager()
    patch_results: list[dict[str, Any]] = []
    db = SessionLocal()
    try:
        for patch_payload in dream.get("candidate_patches", []):
            patch = StrategyPatchData(
                patch_id=patch_payload["patch_id"],
                patch_type=patch_payload["patch_type"],
                target_role=patch_payload.get("target_role"),
                target_persona_scope=patch_payload.get("target_persona_scope"),
                from_version=patch_payload.get("from_version", "v1"),
                to_version=patch_payload.get("to_version", ""),
                source_report_ids=list(patch_payload.get("source_report_ids", [])),
                source_knowledge_doc_ids=list(patch_payload.get("source_knowledge_doc_ids", [])),
                source_evidence_ids=list(patch_payload.get("source_evidence_ids", [])),
                operations=[PatchOperation(**op) for op in patch_payload.get("operations", [])],
                expected_effects=list(patch_payload.get("expected_effects", [])),
                safety_checks=dict(patch_payload.get("safety_checks", {})),
                status=patch_payload.get("status", "validated"),
            )
            candidate_version = manager.create_candidate(patch)
            candidate_card = candidate_version.card
            tournament = runner.run_ab_tournament(
                baseline_version=patch.from_version,
                candidate_version=candidate_version.version,
                target_role=patch.target_role,
                seeds=seeds,
                candidate_patch_ops=patch.operations,
            )
            patch_status = tournament.status
            if patch_status == "promoted":
                final_version = manager.promote(candidate_version.version)
            elif patch_status == "rolled_back":
                final_version = manager.rollback(candidate_version.version)
            else:
                final_version = candidate_version
            saved_patch = db.get(StrategyPatch, patch.patch_id)
            if saved_patch is None:
                raise RuntimeError("Candidate patch was not persisted")
            saved_patch.status = patch_status
            baseline_version = _ensure_agent_version(
                db,
                patch.from_version,
                notes="Track C baseline strategy version",
            )
            challenger_version = _ensure_agent_version(
                db,
                candidate_version.version,
                parent_id=baseline_version.id,
                notes=f"Track C candidate generated from patch {patch.patch_id}",
            )
            db.add(
                EvolutionTournament(
                    id=tournament.tournament_id,
                    baseline_version=tournament.baseline_version,
                    candidate_version=tournament.candidate_version,
                    target_role=tournament.target_role,
                    seeds=tournament.seeds,
                    baseline_results=tournament.baseline_results,
                    candidate_results=tournament.candidate_results,
                    comparison=tournament.comparison,
                    decision=tournament.decision,
                    status=tournament.status,
                )
            )
            db.add(
                EvolutionRound(
                    round_no=(db.query(EvolutionRound).count() + 1),
                    baseline_version_id=baseline_version.id,
                    challenger_version_id=challenger_version.id,
                    games_per_round=len(tournament.seeds),
                    baseline_wins=int(tournament.comparison.get("baseline_wins", 0)),
                    challenger_wins=int(tournament.comparison.get("candidate_wins", 0)),
                    delta_win_rate=(
                        float(tournament.comparison.get("candidate_wins", 0)) / max(len(tournament.seeds), 1)
                        - float(tournament.comparison.get("baseline_wins", 0)) / max(len(tournament.seeds), 1)
                    ),
                    accepted=bool(tournament.decision.get("accepted")),
                    change_log=json.dumps({**patch_payload, "status": patch_status}, ensure_ascii=False),
                    finished_at=_now(),
                )
            )
            patch_results.append(
                {
                    "patch": {**patch_payload, "status": patch_status},
                    "candidate_card": candidate_card.to_dict(),
                    "final_version": asdict(final_version),
                    "tournament": tournament.to_dict(),
                }
            )
        db.commit()
        acceptance_audit = _build_bc_acceptance_audit_from_db(db, limit_games=200)
        leaderboard = [
            {
                "version": item["tournament"]["candidate_version"],
                "baseline_version": item["tournament"]["baseline_version"],
                "target_role": item["tournament"].get("target_role"),
                "games": item["tournament"]["comparison"].get("total_games"),
                "win_rate": (
                    item["tournament"]["comparison"].get("candidate_wins", 0)
                    / max(item["tournament"]["comparison"].get("total_games", 1), 1)
                ),
                "avg_score": item["tournament"]["comparison"].get("candidate_avg_score"),
                "role_task_delta": item["tournament"]["comparison"].get("role_task_score_delta"),
                "critical_mistakes_delta": item["tournament"]["comparison"].get("critical_mistakes_delta"),
                "info_leak_count": item["tournament"]["comparison"].get("info_leak_count"),
                "invalid_action_rate": item["tournament"]["comparison"].get("invalid_action_rate"),
                "fallback_count": item["tournament"]["comparison"].get("candidate_fallback_count"),
                "decision": {"promoted": "promote", "rolled_back": "rollback"}.get(
                    item["tournament"]["status"], "needs_more_trials"
                ),
            }
            for item in patch_results
        ]
        return _clean(
            {
                "dream": dream,
                "patch_results": patch_results,
                "leaderboard": leaderboard,
                "summary": {
                    "knowledge_docs": len(dream.get("knowledge_docs", [])),
                    "validated_patches": len(dream.get("candidate_patches", [])),
                    "promoted": sum(1 for item in patch_results if item["patch"]["status"] == "promoted"),
                    "rolled_back": sum(1 for item in patch_results if item["patch"]["status"] == "rolled_back"),
                    "needs_more_trials": sum(
                        1 for item in patch_results if item["patch"]["status"] == "needs_more_trials"
                    ),
                    "acceptance_pass_rate": acceptance_audit.get("overall_success_rate", 0.0),
                    "acceptance_passed": acceptance_audit.get("passed", False),
                },
                "acceptance_audit": acceptance_audit,
                "acceptance_metrics": acceptance_audit.get("metrics", []),
            }
        )
    finally:
        db.close()


def get_evolution_dashboard() -> dict[str, Any]:
    init_db()
    db = SessionLocal()
    try:
        patches = db.query(StrategyPatch).order_by(StrategyPatch.created_at.desc()).limit(20).all()
        tournaments = db.query(EvolutionTournament).order_by(EvolutionTournament.created_at.desc()).limit(20).all()
        active_versions = (
            db.query(RoleStrategyCard).order_by(RoleStrategyCard.role, RoleStrategyCard.created_at.desc()).all()
        )
        # Only active entries, deduplicated by recommended_action,
        # with non-empty Chinese content, quality >= 0.7
        knowledge_raw = (
            db.query(StrategyKnowledgeDoc)
            .filter(StrategyKnowledgeDoc.status == "active")
            .filter(StrategyKnowledgeDoc.quality_score >= 0.70)
            .filter(StrategyKnowledgeDoc.recommended_action.isnot(None))
            .filter(StrategyKnowledgeDoc.recommended_action != "")
            .order_by(StrategyKnowledgeDoc.quality_score.desc(), StrategyKnowledgeDoc.updated_at.desc())
            .limit(200)
            .all()
        )
        # Dedup: keep only one entry per (role, recommended_action prefix)
        seen = set()
        knowledge = []
        for row in knowledge_raw:
            action = (row.recommended_action or "").strip()
            # Skip English-only entries
            if not any("一" <= c <= "鿿" for c in action):
                continue
            # Skip raw player records (contain player names in situation)
            sit = row.situation_pattern or ""
            if "对局教训" in sit or "对局总结" in sit:
                continue
            key = (row.role, action[:80])
            if key in seen:
                continue
            seen.add(key)
            knowledge.append(row)
        knowledge = knowledge[:50]
        acceptance_audit = _lightweight_bc_acceptance_summary(db)
        return _clean(
            {
                "active_versions": [_role_card_to_dict(row) for row in active_versions],
                "knowledge": [_knowledge_row_to_dict(row) for row in knowledge],
                "patches": [
                    {
                        "patch_id": row.id,
                        "patch_type": row.patch_type,
                        "target_role": row.target_role,
                        "from_version": row.from_version,
                        "to_version": row.to_version,
                        "operations": row.operations or [],
                        "validation_result": row.validation_result or {},
                        "status": row.status,
                        "source_report_ids": row.source_report_ids or [],
                        "source_knowledge_doc_ids": row.source_knowledge_doc_ids or [],
                    }
                    for row in patches
                ],
                "tournaments": [
                    {
                        "tournament_id": row.id,
                        "baseline_version": row.baseline_version,
                        "candidate_version": row.candidate_version,
                        "target_role": row.target_role,
                        "comparison": row.comparison or {},
                        "decision": row.decision or {},
                        "status": row.status,
                    }
                    for row in tournaments
                ],
                "acceptance_audit": acceptance_audit,
                "acceptance_metrics": acceptance_audit.get("metrics", []),
            }
        )
    finally:
        db.close()


def _lightweight_bc_acceptance_summary(db) -> dict[str, Any]:
    """Return fast dashboard acceptance status without running full audit.

    The full B/C audit builds retrieval stores and scans historical artifacts;
    that belongs in explicit acceptance commands, not the dashboard first paint.
    """
    finished_games = db.query(sa_func.count(Game.id)).filter(Game.status == "finished").scalar() or 0
    reviews = db.query(sa_func.count(PublishedReview.id)).scalar() or 0
    knowledge_docs = db.query(sa_func.count(StrategyKnowledgeDoc.id)).scalar() or 0
    tournaments = db.query(sa_func.count(EvolutionTournament.id)).scalar() or 0
    metrics = [
        build_acceptance_step_metric(
            track="B",
            step_id="B-summary",
            name="Finished games available",
            numerator=min(int(finished_games), 1),
            denominator=1,
            threshold=1.0,
            evidence="games.status == finished",
            details={"count": int(finished_games)},
        ),
        build_acceptance_step_metric(
            track="B",
            step_id="B-review-summary",
            name="Published reviews available",
            numerator=min(int(reviews), 1),
            denominator=1,
            threshold=1.0,
            evidence="published_reviews rows",
            details={"count": int(reviews)},
        ),
        build_acceptance_step_metric(
            track="C",
            step_id="C-knowledge-summary",
            name="Strategy knowledge available",
            numerator=min(int(knowledge_docs), 1),
            denominator=1,
            threshold=1.0,
            evidence="strategy_knowledge_docs rows",
            details={"count": int(knowledge_docs)},
        ),
        build_acceptance_step_metric(
            track="C",
            step_id="C-tournament-summary",
            name="Evolution tournaments available",
            numerator=min(int(tournaments), 1),
            denominator=1,
            threshold=1.0,
            evidence="evolution_tournaments rows",
            details={"count": int(tournaments)},
        ),
    ]
    metrics_payload = [asdict(item) for item in metrics]
    passed = all(item.passed for item in metrics)
    return {
        "generated_at": _now().isoformat(),
        "overall_success_rate": sum(float(item["success_rate"]) for item in metrics_payload)
        / max(len(metrics_payload), 1),
        "passed": passed,
        "metrics": metrics_payload,
        "mode": "dashboard_summary",
    }


def list_agent_versions() -> list[dict]:
    db = SessionLocal()
    try:
        rows = db.query(AgentVersion).order_by(AgentVersion.created_at.desc()).all()
        return [
            {
                "id": r.id,
                "name": r.name,
                "agent_type": r.agent_type,
                "model_name": r.model_name,
                "prompt_version": r.prompt_version,
                "config": r.config,
                "parent_version_id": r.parent_version_id,
                "notes": r.notes,
                "created_at": r.created_at.isoformat() if r.created_at else None,
            }
            for r in rows
        ]
    finally:
        db.close()


def register_agent_version(payload: dict) -> dict:
    name = str(payload.get("name") or "").strip()
    if not name:
        raise ValueError("name is required")
    db = SessionLocal()
    try:
        row = AgentVersion(
            name=name,
            agent_type=str(payload.get("agent_type") or "llm"),
            model_name=str(payload.get("model_name") or ""),
            prompt_version=str(payload.get("prompt_version") or "v1"),
            config=payload.get("config") or {},
            parent_version_id=payload.get("parent_version_id"),
            notes=str(payload.get("notes") or ""),
        )
        db.add(row)
        db.commit()
        db.refresh(row)
        return {
            "id": row.id,
            "name": row.name,
            "agent_type": row.agent_type,
            "model_name": row.model_name,
            "prompt_version": row.prompt_version,
            "config": row.config,
            "parent_version_id": row.parent_version_id,
            "notes": row.notes,
            "created_at": row.created_at.isoformat() if row.created_at else None,
        }
    finally:
        db.close()


def list_evolution_rounds(*, limit: int = 20) -> list[dict]:
    db = SessionLocal()
    try:
        rows = db.query(EvolutionRound).order_by(EvolutionRound.round_no.desc()).limit(limit).all()
        return [
            {
                "id": r.id,
                "round_no": r.round_no,
                "baseline_version_id": r.baseline_version_id,
                "challenger_version_id": r.challenger_version_id,
                "games_per_round": r.games_per_round,
                "baseline_wins": r.baseline_wins,
                "challenger_wins": r.challenger_wins,
                "delta_win_rate": r.delta_win_rate,
                "accepted": r.accepted,
                "change_log": r.change_log,
                "started_at": r.started_at.isoformat() if r.started_at else None,
                "finished_at": r.finished_at.isoformat() if r.finished_at else None,
            }
            for r in rows
        ]
    finally:
        db.close()


# ---------------------------------------------------------------------------
# Runtime + aggregate metrics for Track B/C dashboards
# ---------------------------------------------------------------------------
