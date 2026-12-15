from __future__ import annotations

import re
from datetime import datetime
from datetime import timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.db.models import AgentDecision
from backend.db.models import PublishedReview
from backend.db.models import StrategyKnowledgeDoc
from backend.db.models import TrackCPostGameJob
from backend.eval.evolution import StrategyKnowledgeDoc as StrategyKnowledgeDocData
from backend.infrastructure.persistence.common import _now


def eligible_learning_sources(db: Session, sources: set[str]) -> set[str]:
    """Reports can be published before learning completes, or from simulated games."""
    if not sources:
        return set()
    return {
        mid
        for mid, metadata in db.query(PublishedReview.game_id, TrackCPostGameJob.extra_metadata)
        .join(TrackCPostGameJob, TrackCPostGameJob.game_id == PublishedReview.game_id)
        .filter(
            PublishedReview.game_id.in_(sources),
            PublishedReview.status == "approved",
            PublishedReview.publish_allowed.is_(True),
            TrackCPostGameJob.status == "completed",
            ~select(AgentDecision.id)
            .where(AgentDecision.game_id == PublishedReview.game_id, AgentDecision.provider == "fake")
            .exists(),
        )
        if (metadata or {}).get("learning_status") == "completed"
        and not metadata.get("learning_block_reason")
        and not metadata.get("trace_gaps")
    }


def _to_iso(value: Any) -> str | None:
    if value is None:
        return None
    if hasattr(value, "isoformat"):
        return value.isoformat()
    return str(value)


def _parse_datetime(value: Any) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed


def _knowledge_row_to_dict(row: StrategyKnowledgeDoc) -> dict[str, Any]:
    return {
        "doc_id": row.id,
        "doc_type": row.doc_type,
        "role": row.role,
        "phase": row.phase,
        "persona_scope": row.persona_scope,
        "situation_pattern": row.situation_pattern,
        "trigger_conditions": row.trigger_conditions or [],
        "recommended_action": row.recommended_action,
        "avoid_action": row.avoid_action,
        "rationale": row.rationale,
        "evidence_summary": row.evidence_summary,
        "source_report_ids": row.source_report_ids or [],
        "source_item_ids": row.source_item_ids or [],
        "source_event_ids": row.source_event_ids or [],
        "counterfactual_ids": row.counterfactual_ids or [],
        "expected_metric_effects": row.expected_metric_effects or [],
        "quality_score": row.quality_score or 0.0,
        "confidence": row.confidence or 0.0,
        "usage_count": row.usage_count or 0,
        "success_count": row.success_count or 0,
        "failure_count": row.failure_count or 0,
        "status": row.status,
        "tags": row.tags or [],
        "experiment_id": getattr(row, "experiment_id", None),
        "source_game_id": getattr(row, "source_game_id", None),
        "source_decision_id": getattr(row, "source_decision_id", None),
        "knowledge_epoch": getattr(row, "knowledge_epoch", 0) or 0,
        "version_group": getattr(row, "version_group", None),
        "doc_version": getattr(row, "doc_version", "v1") or "v1",
        "parent_doc_id": getattr(row, "parent_doc_id", None),
        "supersedes_doc_ids": getattr(row, "supersedes_doc_ids", None) or [],
        "maturity": getattr(row, "maturity", "raw") or "raw",
        "validated_at": _to_iso(getattr(row, "validated_at", None)),
        "last_used_at": _to_iso(getattr(row, "last_used_at", None)),
        "created_at": _to_iso(row.created_at),
        "updated_at": _to_iso(row.updated_at),
        # L0-L4 Confidence Tier
        "confidence_tier": row.confidence_tier or "L3_strategic",
        "judge_agreement": row.judge_agreement,
        "times_upvoted": row.times_upvoted or 0,
        "contradiction_count": row.contradiction_count or 0,
        "games_since_creation": row.games_since_creation or 0,
        "human_verdict": row.human_verdict,
        # Access Control
        "visibility_scope": row.visibility_scope or "public",
        "allowed_roles": row.allowed_roles,
        "deidentified": bool(row.deidentified),
        "contains_current_game_private_info": bool(row.contains_current_game_private_info),
        # Applicability
        "applicability_role": row.applicability_role,
        "applicability_phase": row.applicability_phase,
        "min_players": row.min_players,
        "max_players": row.max_players,
        "required_public_facts": row.required_public_facts or [],
        "forbidden_public_facts": row.forbidden_public_facts or [],
        "required_private_state": row.required_private_state or [],
    }


def _upsert_strategy_knowledge_rows(db, docs: list[StrategyKnowledgeDocData]) -> list[dict[str, Any]]:
    """Upsert strategy knowledge with cross-game deduplication.

    Deduplicate exact advice within a role, phase, document type and experiment.
    If the same strategy is extracted from multiple games, the rows are merged:
    - quality_score becomes weighted average by source game count
    - source_report_ids are unioned
    - usage_count changes only on actual retrieval feedback

    New rows start as candidates. The lifecycle job governs promotion.
    """
    saved: list[dict[str, Any]] = []
    seen_in_batch: set[str] = set()

    for doc in docs:
        # ── Content quality gates ──
        action = (doc.recommended_action or "").strip()
        sit = (doc.situation_pattern or "").strip()

        if not action or re.search(r"option_id|target_id|P\d+-[a-f0-9]{6,}", action, re.I):
            continue

        # Reject low-quality (noise from reflection/generic summaries)
        if (doc.quality_score or 0) < 0.70:
            continue

        # Reject English-only entries (no CJK characters)
        if not any("一" <= c <= "鿿" for c in action):
            continue

        # Reject raw per-game summaries (not abstract strategies)
        if "视角发现的规律" in sit or "完成了" in action or "本局作为" in action:
            continue

        # Reject raw player records
        if "对局教训" in sit or "对局总结" in sit:
            continue

        source_report_ids = list(doc.source_report_ids or [])
        source_item_ids = list(doc.source_item_ids or [])
        source_event_ids = list(doc.source_event_ids or [])
        source_game_id = getattr(doc, "source_game_id", None) or (source_report_ids[0] if source_report_ids else None)
        source_decision_id = getattr(doc, "source_decision_id", None) or (
            source_item_ids[0] if source_item_ids else None
        )

        # ── Cross-game dedup key ──
        key = (doc.role, doc.phase or "", action, doc.doc_type, doc.experiment_id, doc.doc_version)

        # Dedup within batch
        if str(key) in seen_in_batch:
            continue
        seen_in_batch.add(str(key))

        # Serialize short read/merge/write transactions across analysis workers. No provider calls under lock.
        if len(seen_in_batch) == 1 and getattr(db, "bind", None) is not None and db.bind.dialect.name == "postgresql":
            db.connection().exec_driver_sql("SELECT pg_advisory_xact_lock(hashtext('werewolf_strategy_merge'))")
        existing = (
            db.query(StrategyKnowledgeDoc)
            .filter(
                StrategyKnowledgeDoc.role == doc.role,
                StrategyKnowledgeDoc.phase == (doc.phase or ""),
                StrategyKnowledgeDoc.recommended_action == action,
                StrategyKnowledgeDoc.doc_type == doc.doc_type,
                StrategyKnowledgeDoc.experiment_id == doc.experiment_id,
                StrategyKnowledgeDoc.doc_version == doc.doc_version,
            )
            .first()
        )

        if existing is not None:
            # ── Merge with existing ──
            previous_sources = set(existing.source_report_ids or [])
            existing_games = len(previous_sources)
            new_games = len(set(source_report_ids) - previous_sources)
            if not new_games and set(source_item_ids).issubset(existing.source_item_ids or []):
                continue
            total_games = existing_games + new_games
            if total_games > 0:
                existing.quality_score = round(
                    (existing.quality_score * existing_games + doc.quality_score * new_games) / total_games, 4
                )
            # Union source identifiers independently to preserve the evidence chain.
            merged_sources = sorted(set((existing.source_report_ids or []) + source_report_ids))
            merged_items = sorted(set((existing.source_item_ids or []) + source_item_ids))
            existing.source_report_ids = merged_sources
            existing.source_item_ids = merged_items
            existing.source_event_ids = sorted(set((existing.source_event_ids or []) + source_event_ids))
            existing.confidence = max(existing.confidence or 0, doc.confidence or 0)
            if hasattr(existing, "experiment_id") and not getattr(existing, "experiment_id", None):
                existing.experiment_id = getattr(doc, "experiment_id", None)
            if hasattr(existing, "source_game_id") and not getattr(existing, "source_game_id", None):
                existing.source_game_id = source_game_id
            if hasattr(existing, "source_decision_id") and not getattr(existing, "source_decision_id", None):
                existing.source_decision_id = source_decision_id
            existing.knowledge_epoch = max(
                int(existing.knowledge_epoch or 0), int(getattr(doc, "knowledge_epoch", 0) or 0)
            )
            existing.version_group = existing.version_group or getattr(doc, "version_group", None)
            existing.doc_version = getattr(doc, "doc_version", None) or existing.doc_version or "v1"
            existing.parent_doc_id = existing.parent_doc_id or getattr(doc, "parent_doc_id", None)
            existing.supersedes_doc_ids = sorted(
                set((existing.supersedes_doc_ids or []) + list(getattr(doc, "supersedes_doc_ids", []) or []))
            )
            existing.maturity = getattr(doc, "maturity", None) or existing.maturity or "raw"
            existing.validated_at = _parse_datetime(getattr(doc, "validated_at", None)) or existing.validated_at
            existing.last_used_at = _parse_datetime(getattr(doc, "last_used_at", None)) or existing.last_used_at
            existing.updated_at = _now()

            # Note: promotion from candidate → active is handled explicitly
            # via scripts/promote.py (quality/cluster/feedback/prune modes).
            # New entries always start as candidate; cross-game dedup still
            # merges quality scores and source IDs for future promotion decisions.

            saved.append(_knowledge_row_to_dict(existing))
        else:
            # ── New entry ──
            row = StrategyKnowledgeDoc(id=doc.doc_id)
            db.add(row)
            row.doc_type = doc.doc_type
            row.role = doc.role
            row.phase = doc.phase
            row.persona_scope = doc.persona_scope
            row.situation_pattern = doc.situation_pattern
            row.trigger_conditions = doc.trigger_conditions or []
            row.recommended_action = doc.recommended_action
            row.avoid_action = doc.avoid_action
            row.rationale = doc.rationale
            row.evidence_summary = doc.evidence_summary
            row.source_report_ids = source_report_ids
            row.source_item_ids = source_item_ids
            row.source_event_ids = source_event_ids
            row.counterfactual_ids = doc.counterfactual_ids or []
            row.expected_metric_effects = doc.expected_metric_effects or []
            row.quality_score = doc.quality_score
            row.confidence = doc.confidence
            row.usage_count = 0
            row.success_count = 0
            row.failure_count = 0
            # Promotion is handled separately by the knowledge lifecycle.
            row.status = "candidate"
            row.tags = doc.tags or []
            if hasattr(row, "experiment_id"):
                row.experiment_id = getattr(doc, "experiment_id", None)
            if hasattr(row, "source_game_id"):
                row.source_game_id = source_game_id
            if hasattr(row, "source_decision_id"):
                row.source_decision_id = source_decision_id
            row.knowledge_epoch = int(getattr(doc, "knowledge_epoch", 0) or 0)
            row.version_group = getattr(doc, "version_group", None)
            row.doc_version = getattr(doc, "doc_version", None) or "v1"
            row.parent_doc_id = getattr(doc, "parent_doc_id", None)
            row.supersedes_doc_ids = list(getattr(doc, "supersedes_doc_ids", []) or [])
            row.maturity = getattr(doc, "maturity", None) or "raw"
            row.validated_at = _parse_datetime(getattr(doc, "validated_at", None))
            row.last_used_at = _parse_datetime(getattr(doc, "last_used_at", None))

            row.confidence_tier = getattr(doc, "confidence_tier", None) or "L3_strategic"
            row.judge_agreement = getattr(doc, "judge_agreement", None)
            row.times_upvoted = 0
            row.contradiction_count = 0
            row.games_since_creation = 0
            row.human_verdict = None

            row.visibility_scope = "public"
            row.allowed_roles = None
            row.deidentified = True
            row.contains_current_game_private_info = False

            row.applicability_role = getattr(doc, "applicability_role", None)
            row.applicability_phase = getattr(doc, "applicability_phase", None)
            row.min_players = getattr(doc, "min_players", None)
            row.max_players = getattr(doc, "max_players", None)
            row.required_public_facts = getattr(doc, "required_public_facts", None) or []
            row.forbidden_public_facts = getattr(doc, "forbidden_public_facts", None) or []
            row.required_private_state = getattr(doc, "required_private_state", None) or []

            saved.append(_knowledge_row_to_dict(row))

    return saved
