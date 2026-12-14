"""Freeze a bounded, de-identified set of advice on the first claim of a match."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.db.models import AgentDecision
from backend.db.models import PublishedReview
from backend.db.models import StrategyKnowledgeDoc
from backend.db.models import TrackCPostGameJob
from backend.domains.werewolf.lessons import advice_for


def snapshot_advice(db: Session, match_id: str, roles: list[str], player_count: int) -> dict[str, dict[str, list[str]]]:
    docs = (
        db.query(StrategyKnowledgeDoc)
        .filter(
            StrategyKnowledgeDoc.status == "active",
            StrategyKnowledgeDoc.role.in_(roles),
            StrategyKnowledgeDoc.doc_type == "per_step_lesson",
            StrategyKnowledgeDoc.doc_version == "advice-v2",
            StrategyKnowledgeDoc.experiment_id.is_(None),
            StrategyKnowledgeDoc.persona_scope.is_(None),
            StrategyKnowledgeDoc.deidentified.is_(True),
            StrategyKnowledgeDoc.contains_current_game_private_info.is_(False),
            StrategyKnowledgeDoc.visibility_scope.in_(("public", "global_deidentified")),
            StrategyKnowledgeDoc.quality_score >= 0.75,
        )
        .order_by(StrategyKnowledgeDoc.quality_score.desc(), StrategyKnowledgeDoc.id)
        .limit(128)
        .all()
    )
    sources = {mid for doc in docs for mid in (doc.source_report_ids or []) if isinstance(mid, str)}
    if not sources:
        return {}
    # Reports may exist before the analysis job finishes. Missing jobs are
    # unverified sources, as are failed attempts or completed but blocked jobs.
    approved = {
        mid
        for mid, metadata in db.query(PublishedReview.game_id, TrackCPostGameJob.extra_metadata)
        .join(TrackCPostGameJob, TrackCPostGameJob.game_id == PublishedReview.game_id)
        .filter(
            PublishedReview.game_id.in_(sources),
            PublishedReview.status == "approved",
            PublishedReview.publish_allowed.is_(True),
            TrackCPostGameJob.status == "completed",
            # Historical simulations may carry a completed learning flag.
            ~select(AgentDecision.id)
            .where(AgentDecision.game_id == PublishedReview.game_id, AgentDecision.provider == "fake")
            .exists(),
        )
        if (metadata or {}).get("learning_status") == "completed"
    }
    result = {}
    for doc in docs:
        ids = set(doc.source_report_ids or [])
        if match_id in ids or len(ids) < 2 or not ids.issubset(approved):
            continue
        if (
            doc.human_verdict in {"rejected", "revised"}
            or doc.contradiction_count
            or doc.allowed_roles
            or doc.required_public_facts
            or doc.forbidden_public_facts
            or doc.required_private_state
            or doc.applicability_role not in (None, "", doc.role)
            or doc.applicability_phase not in (None, "", doc.phase)
            or (doc.min_players and player_count < doc.min_players)
            or (doc.max_players and player_count > doc.max_players)
        ):
            continue
        # Reconstruct from a closed vocabulary. No source identifiers, free text or role rosters cross the boundary.
        allowed = {
            advice_for(doc.phase, doc.role, action)
            for action in ("vote", "talk", "attack", "guard", "divine", "witch_save", "witch_poison", "shoot")
        }
        if not doc.recommended_action or doc.recommended_action not in allowed:
            continue
        tips = result.setdefault(doc.role, {}).setdefault(doc.phase, [])
        if len(tips) < 2 and doc.recommended_action not in tips:
            tips.append(doc.recommended_action)
    return result
