"""Freeze a bounded, de-identified set of advice on the first claim of a match."""

from __future__ import annotations

from sqlalchemy.orm import Session

from backend.db.models import StrategyKnowledgeDoc
from backend.domains.werewolf.lessons import AUDIT_ONLY
from backend.domains.werewolf.lessons import allowed_advice
from backend.infrastructure.persistence.knowledge import eligible_learning_sources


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
    approved = eligible_learning_sources(db, sources)
    result = {}
    for doc in docs:
        ids = set(doc.source_report_ids or [])
        if match_id in ids or len(ids) < 2 or not ids.issubset(approved):
            continue
        if (
            AUDIT_ONLY in (doc.tags or [])
            or doc.human_verdict in {"rejected", "revised"}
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
        if not allowed_advice(doc.phase, doc.role, doc.recommended_action):
            continue
        tips = result.setdefault(doc.role, {}).setdefault(doc.phase, [])
        if len(tips) < 2 and doc.recommended_action not in tips:
            tips.append(doc.recommended_action)
    return result
