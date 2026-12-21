from __future__ import annotations

from dataclasses import asdict
from datetime import datetime
from datetime import timezone
from typing import Any

from backend.db.database import SessionLocal
from backend.db.database import init_db
from backend.db.models import KnowledgeUsageFeedback
from backend.db.models import Player
from backend.db.models import PublishedReview
from backend.db.models import RoleStrategyCard
from backend.db.models import StrategyKnowledgeDoc
from backend.db.models import StrategyPatch
from backend.eval.evolution import DreamJob
from backend.eval.evolution import StrategyKnowledgeDoc as StrategyKnowledgeDocData
from backend.eval.evolution import StrategyKnowledgeStore
from backend.eval.evolution import StrategyRetrievalQuery
from backend.eval.evolution import TournamentRunner
from backend.eval.track_b import reconstruct_review_report
from backend.infrastructure.persistence.common import _clean
from backend.infrastructure.persistence.history import get_review_reports
from backend.infrastructure.persistence.knowledge import _knowledge_row_to_dict
from backend.infrastructure.persistence.knowledge import _upsert_strategy_knowledge_rows
from backend.infrastructure.persistence.knowledge import eligible_learning_sources


def extract_strategy_knowledge_from_game(game_id: str) -> list[dict[str, Any]]:
    init_db()
    with SessionLocal() as db:
        if game_id not in eligible_learning_sources(db, {game_id}):
            return []
    payload = get_review_reports(game_id)
    if not payload or payload.get("status") != "approved":
        return []
    report_payload = payload.get("review_report") or payload
    report = reconstruct_review_report(report_payload)
    validation = payload.get("validation_result") or report.metadata.get("validation_result") or {}
    if validation:
        report.metadata["validation_result"] = validation
    if payload.get("publish_allowed") is not None:
        report.metadata["quality_passed"] = bool(payload.get("publish_allowed"))
    from backend.eval.evolution import StrategyKnowledgeDocExtractor

    docs = StrategyKnowledgeDocExtractor().extract([report])
    db = SessionLocal()
    try:
        saved = _upsert_strategy_knowledge_rows(db, docs)
        db.commit()
        return _clean(saved)
    finally:
        db.close()


def list_strategy_knowledge(
    *,
    role: str | None = None,
    phase: str | None = None,
    status: str | None = None,
    limit: int = 100,
) -> list[dict[str, Any]]:
    init_db()
    db = SessionLocal()
    try:
        query = db.query(StrategyKnowledgeDoc)
        if role:
            query = query.filter(StrategyKnowledgeDoc.role == role)
        if phase:
            query = query.filter(StrategyKnowledgeDoc.phase == phase)
        if status:
            query = query.filter(StrategyKnowledgeDoc.status == status)
        rows = query.all()
        superseded_doc_ids = {
            old_id
            for row in rows
            if (row.status or "") in {"active", "candidate"} and (row.maturity or "raw") in {"refined", "canonical"}
            for old_id in (row.supersedes_doc_ids or [])
        }
        rows = [row for row in rows if row.id not in superseded_doc_ids]
        maturity_rank = {"canonical": 2, "refined": 1, "raw": 0}
        rows.sort(
            key=lambda row: (
                maturity_rank.get(row.maturity or "raw", 0),
                int(row.knowledge_epoch or 0),
                float(row.quality_score or 0.0),
                row.validated_at or row.updated_at or row.created_at or datetime.min.replace(tzinfo=timezone.utc),
            ),
            reverse=True,
        )
        rows = rows[:limit]
        return _clean([_knowledge_row_to_dict(row) for row in rows])
    finally:
        db.close()


def retrieve_strategy_knowledge(query: StrategyRetrievalQuery) -> list[dict[str, Any]]:
    """Retrieve strategy knowledge with the 4-filter safety pipeline.

    Filters (all must pass):
      1. confidence_allowed — L0-L3 only, no rejected, L3 with high agreement
      2. visibility_allowed — agent role/wolf status can see this
      3. leaks_current_game_private_info — no current-game info leak
      4. applicability_matches — knowledge applies to current situation
    """
    init_db()
    db = SessionLocal()
    try:
        rows = db.query(StrategyKnowledgeDoc).filter(StrategyKnowledgeDoc.status.in_(["active", "candidate"])).all()
        store = StrategyKnowledgeStore()
        docs = [StrategyKnowledgeDocData(**_knowledge_row_to_dict(row)) for row in rows]
        store.upsert_many(docs)

        # Get raw candidates from BM25 + embedding hybrid search
        candidates_raw = store.retrieve(query)
        candidates = [asdict(item) for item in candidates_raw]

        # Apply 4-filter pipeline from knowledge_confidence
        from backend.eval.knowledge_confidence import applicability_matches
        from backend.eval.knowledge_confidence import confidence_allowed
        from backend.eval.knowledge_confidence import leaks_current_game_private_info
        from backend.eval.knowledge_confidence import visibility_allowed

        public_facts = set(query.situation_tags or [])
        private_state = set()

        filtered: list[dict[str, Any]] = []
        for doc in candidates:
            if not confidence_allowed(doc):
                continue
            is_wolf = query.role in {"Werewolf", "WhiteWolfKing", "BigBadWolf", "WolfCub", "AlphaWolf"}
            if not visibility_allowed(doc, query.role, is_wolf):
                continue
            if leaks_current_game_private_info(doc, getattr(query, "game_id", "") or ""):
                continue
            if not applicability_matches(
                doc,
                query.role,
                query.phase or "",
                getattr(query, "rule_variant", "standard_competition_v1") or "standard_competition_v1",
                getattr(query, "player_count", 0) or 0,
                public_facts,
                private_state,
            ):
                continue
            if doc.get("status") in ("disputed", "deprecated"):
                continue
            filtered.append(doc)

        filtered.sort(key=lambda d: d.get("quality_score", 0.0), reverse=True)
        return _clean(filtered[: query.top_k])
    finally:
        db.close()


def deprecate_strategy_knowledge(doc_id: str, reason: str = "") -> dict[str, Any]:
    init_db()
    db = SessionLocal()
    try:
        row = db.query(StrategyKnowledgeDoc).filter(StrategyKnowledgeDoc.id == doc_id).first()
        if row is None:
            raise KeyError(doc_id)
        row.status = "deprecated"
        tags = set(row.tags or [])
        if reason:
            tags.add(f"deprecated:{reason}")
        row.tags = sorted(tags)
        db.commit()
        return _clean(_knowledge_row_to_dict(row))
    finally:
        db.close()


def record_knowledge_usage(payload: dict[str, Any]) -> dict[str, Any]:
    init_db()
    db = SessionLocal()
    try:
        has_helpful = "helpful" in payload and payload.get("helpful") is not None
        used = bool(payload.get("used", False))
        row = KnowledgeUsageFeedback(
            game_id=str(payload.get("game_id") or ""),
            decision_id=payload.get("decision_id"),
            player_id=str(payload.get("player_id") or ""),
            knowledge_doc_id=str(payload.get("knowledge_doc_id") or ""),
            retrieved=bool(payload.get("retrieved", True)),
            used=used,
            decision_outcome=str(payload.get("decision_outcome") or ""),
            score_delta=float(payload.get("score_delta") or 0.0),
            helpful=bool(payload.get("helpful", False)) if has_helpful else False,
            extra_metadata=payload.get("metadata") or {},
        )
        db.add(row)
        doc = db.query(StrategyKnowledgeDoc).filter(StrategyKnowledgeDoc.id == row.knowledge_doc_id).first()
        if doc is not None:
            if used and has_helpful:
                doc.usage_count = int(doc.usage_count or 0) + 1
                if row.helpful:
                    doc.success_count = int(doc.success_count or 0) + 1
                else:
                    doc.failure_count = int(doc.failure_count or 0) + 1
            should_deprecate = (
                doc.failure_count >= 3
                and doc.success_count == 0
                and (doc.status != "active" or (doc.quality_score or 0) < 0.85)
            )
            if should_deprecate:
                doc.status = "deprecated"
        db.commit()
        return {"id": row.id, "knowledge_doc_id": row.knowledge_doc_id, "helpful": row.helpful}
    finally:
        db.close()


def run_dream_job(
    report_ids: list[str] | None = None, *, from_version: str = "v1", evaluation_seeds: list[int] | None = None
) -> dict[str, Any]:
    init_db()
    db = SessionLocal()
    try:
        query = db.query(PublishedReview).filter(PublishedReview.publish_allowed.is_(True))
        if report_ids:
            query = query.filter(PublishedReview.id.in_(report_ids) | PublishedReview.game_id.in_(report_ids))
        rows = query.order_by(PublishedReview.published_at.desc(), PublishedReview.created_at.desc()).limit(30).all()
        eligible = eligible_learning_sources(db, {row.game_id for row in rows})
        reports = []
        for row in rows:
            if row.game_id not in eligible or not row.report_json:
                continue
            report = reconstruct_review_report(row.report_json)
            report.metadata["validation_result"] = row.validation_result or {
                "passed": bool(row.publish_allowed),
                "publish_allowed": bool(row.publish_allowed),
                "score": row.score,
            }
            report.metadata["quality_passed"] = bool(row.publish_allowed)
            reports.append(report)
        job = DreamJob()
        result = job.run(reports)
        if evaluation_seeds is not None:
            # 补丁只引用入选的来源局。老档可能没有种子，按实际座次和身份核对，写入前拒绝串局。
            sources = {mid: [] for patch in result.candidate_patches for mid in patch.source_report_ids}
            for mid, seat, role in db.query(Player.game_id, Player.seat_no, Player.role).filter(
                Player.game_id.in_(sources)
            ):
                sources[mid].append((seat, role))
            TournamentRunner.validate_lineups(
                evaluation_seeds,
                players=TournamentRunner.PLAYER_COUNT,
                training={tuple(sorted(seats)) for seats in sources.values()},
            )
        saved_docs = _upsert_strategy_knowledge_rows(db, result.knowledge_docs)
        saved_patches: list[dict[str, Any]] = []
        for patch in result.candidate_patches:
            row = StrategyPatch(id=patch.patch_id)
            row.patch_type = patch.patch_type
            row.target_role = patch.target_role
            row.target_persona_scope = patch.target_persona_scope
            row.from_version = patch.from_version
            row.to_version = patch.to_version
            row.source_report_ids = patch.source_report_ids
            row.source_knowledge_doc_ids = patch.source_knowledge_doc_ids
            row.source_evidence_ids = patch.source_evidence_ids
            row.operations = [asdict(operation) for operation in patch.operations]
            row.expected_effects = patch.expected_effects
            row.safety_checks = patch.safety_checks
            row.validation_result = patch.safety_checks.get("validation") or {}
            row.status = patch.status
            db.merge(row)
            saved_patches.append(asdict(patch))
        db.commit()
        payload = {
            "knowledge_docs": saved_docs,
            "candidate_patches": saved_patches,
            "summary": asdict(result.summary),
        }
        return _clean(payload)
    finally:
        db.close()


def _role_card_to_dict(row: RoleStrategyCard) -> dict[str, Any]:
    return {
        "card_id": row.id,
        "role": row.role,
        "version": row.version,
        "parent_version": row.parent_version,
        "goal": row.goal,
        "speech_policy": row.speech_policy or [],
        "vote_policy": row.vote_policy or [],
        "skill_policy": row.skill_policy or [],
        "risk_rules": row.risk_rules or [],
        "retrieval_policy": row.retrieval_policy or {},
        "status": row.status,
        "created_from_patch_id": row.created_from_patch_id,
        "created_at": row.created_at.isoformat() if row.created_at else None,
    }


def list_role_strategy_cards(role: str | None = None) -> list[dict[str, Any]]:
    init_db()
    db = SessionLocal()
    try:
        query = db.query(RoleStrategyCard)
        if role:
            query = query.filter(RoleStrategyCard.role == role)
        rows = query.order_by(RoleStrategyCard.role, RoleStrategyCard.created_at.desc()).all()
        return _clean([_role_card_to_dict(row) for row in rows])
    finally:
        db.close()


def apply_strategy_patch(patch_id: str) -> dict[str, Any]:
    init_db()
    db = SessionLocal()
    try:
        patch = db.query(StrategyPatch).filter(StrategyPatch.id == patch_id).first()
        if patch is None:
            raise KeyError(patch_id)
        role = patch.target_role or "global"
        baseline = (
            db.query(RoleStrategyCard)
            .filter(RoleStrategyCard.role == role, RoleStrategyCard.version == patch.from_version)
            .first()
        )
        if baseline is None:
            baseline = RoleStrategyCard(
                role=role,
                version=patch.from_version,
                parent_version=None,
                goal=f"{role} baseline strategy",
                speech_policy=["基于当前可见事实发言，给出明确但不过度绝对的判断。"],
                vote_policy=["投票前核对公开发言、票型和已确认信息。"],
                skill_policy=["技能使用优先服务角色任务和阵营收益。"],
                risk_rules=["不得引用隐藏身份或历史局具体玩家。"],
                retrieval_policy={"top_k": 3, "min_quality": 0.4},
                status="active",
            )
            db.add(baseline)
        card = RoleStrategyCard(
            role=role,
            version=patch.to_version,
            parent_version=baseline.version,
            goal=baseline.goal,
            speech_policy=list(baseline.speech_policy or []),
            vote_policy=list(baseline.vote_policy or []),
            skill_policy=list(baseline.skill_policy or []),
            risk_rules=list(baseline.risk_rules or []),
            retrieval_policy=dict(baseline.retrieval_policy or {}),
            status="candidate",
            created_from_patch_id=patch.id,
        )
        for operation in patch.operations or []:
            section = operation.get("section")
            if section in {"speech_policy", "vote_policy", "skill_policy", "risk_rules"}:
                values = list(getattr(card, section) or [])
                values.append(str(operation.get("new_value") or ""))
                setattr(card, section, values)
        patch.status = "applied"
        db.add(card)
        db.commit()
        return _clean(_role_card_to_dict(card))
    finally:
        db.close()
