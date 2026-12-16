from __future__ import annotations

from typing import Any

from sqlalchemy import func
from sqlalchemy import select

from backend.db.analysis_claim import guard_analysis_write
from backend.db.database import SessionLocal
from backend.db.models import AgentDecision
from backend.db.models import DecisionEvaluation
from backend.db.models import Game
from backend.db.models import PublishedReview
from backend.db.models import StrategyKnowledgeDoc
from backend.db.models import TrackCPostGameJob
from backend.db.transactions import write_transaction
from backend.infrastructure.persistence.knowledge import advice_source_filter
from backend.infrastructure.persistence.knowledge import promote_advice
from backend.infrastructure.persistence.knowledge import provider_block_reason
from backend.infrastructure.persistence.reviews import trace_gaps

CURRENT_VERSION = "per-step-v5-dialogue-quality"


def _latest_scores(db, game_id: str):
    # Historical scores remain available for audits. A retry must not double the denominator.
    ranked = (
        select(
            DecisionEvaluation.id,
            func.row_number()
            .over(
                partition_by=DecisionEvaluation.decision_id,
                order_by=(DecisionEvaluation.created_at.desc(), DecisionEvaluation.evaluator_version.desc()),
            )
            .label("position"),
        )
        .where(DecisionEvaluation.game_id == game_id)
        .subquery()
    )
    return db.query(DecisionEvaluation).filter(
        DecisionEvaluation.id.in_(select(ranked.c.id).where(ranked.c.position == 1))
    )


class AnalysisRepository:
    """Persistence facade for post-game analysis and strategy knowledge."""

    def save_decision_scores(
        self,
        game_id: str,
        scores: list[Any],
        *,
        evaluator_version: str = CURRENT_VERSION,
        evaluator_model: str | None = None,
    ) -> int:
        with SessionLocal() as db:
            guard_analysis_write(db)
            persisted = 0
            existing = {
                row.decision_id: row
                for row in db.query(DecisionEvaluation).filter_by(game_id=game_id, evaluator_version=evaluator_version)
            }
            for score in scores:
                decision_id = str(score.decision_id)
                row = existing.get(decision_id)
                if row is None:
                    row = DecisionEvaluation(
                        game_id=game_id,
                        decision_id=decision_id,
                        evaluator_version=evaluator_version,
                    )
                    db.add(row)
                    existing[decision_id] = row
                row.player_id = str(score.player_id)
                row.day = int(score.day or 0)
                row.phase = str(score.phase or "")
                row.action_type = str(score.action_type or "")
                row.role = str(score.role or "")
                row.correctness = float(score.correctness or 0.0)
                row.reasoning_quality = float(score.reasoning_quality or 0.0)
                row.timeliness = float(score.timeliness or 0.0)
                row.impact = float(score.impact or 0.0)
                row.overall_score = float(score.overall_score or 0.0)
                row.scoring_tier = str(score.scoring_tier or "deterministic")
                row.evidence = list(score.evidence or [])
                row.alternative = str(score.alternative or "")
                row.is_highlight = row.overall_score >= 0.75
                row.is_mistake = row.overall_score <= 0.30
                row.evaluator_model = evaluator_model if score.scoring_tier in {"light_llm", "heavy_llm"} else None
                row.extra_metadata = dict(score.metadata or {})
                persisted += 1
            db.commit()
            return persisted

    def promote_advice(self, game_id: str) -> int:
        """Recheck candidates from a completed analysis, for offline maintenance."""
        with write_transaction(SessionLocal) as db:
            guard_analysis_write(db)
            return promote_advice(db, game_id)

    def get_summary(self, game_id: str) -> dict[str, Any] | None:
        with SessionLocal() as db:
            game = db.query(Game).filter(Game.id == game_id).first()
            if game is None:
                return None
            job = db.query(TrackCPostGameJob).filter(TrackCPostGameJob.game_id == game_id).first()
            decision_count = (
                db.query(func.count(AgentDecision.id)).filter(AgentDecision.game_id == game_id).scalar() or 0
            )
            score_query = _latest_scores(db, game_id)
            tiers = dict(
                score_query.with_entities(DecisionEvaluation.scoring_tier, func.count())
                .group_by(DecisionEvaluation.scoring_tier)
                .all()
            )
            versions = dict(
                score_query.with_entities(DecisionEvaluation.evaluator_version, func.count())
                .group_by(DecisionEvaluation.evaluator_version)
                .all()
            )
            evaluated_count = sum(tiers.values())
            dialogue_rows = score_query.with_entities(DecisionEvaluation.extra_metadata).all()
            dialogue_scores = []
            skill_load_count = 0
            challenge_scores = []
            reply_scores = []
            skill_scores = []
            other_dialogue_scores = []
            for (metadata,) in dialogue_rows:
                metadata = metadata if isinstance(metadata, dict) else {}
                metric = metadata.get("dialogue_quality")
                if isinstance(metric, dict) and isinstance(metric.get("score"), (int, float)):
                    dialogue_scores.append(metric)
                    (challenge_scores if metric.get("mode") == "challenge" else reply_scores).append(metric)
                if "werewolf.challenge_and_reply" in (metadata.get("loaded_skills") or []):
                    skill_load_count += 1
                    if isinstance(metric, dict) and isinstance(metric.get("score"), (int, float)):
                        skill_scores.append(float(metric["score"]))
                elif isinstance(metric, dict) and isinstance(metric.get("score"), (int, float)):
                    other_dialogue_scores.append(float(metric["score"]))
            average_score, highlight_count, mistake_count = score_query.with_entities(
                func.avg(DecisionEvaluation.overall_score),
                func.count().filter(DecisionEvaluation.is_highlight.is_(True)),
                func.count().filter(DecisionEvaluation.is_mistake.is_(True)),
            ).one()
            review = db.query(PublishedReview).filter(PublishedReview.game_id == game_id).first()
            strategy_rows = (
                db.query(StrategyKnowledgeDoc.status, func.count(StrategyKnowledgeDoc.id))
                .filter(advice_source_filter(db, game_id))
                .group_by(StrategyKnowledgeDoc.status)
                .all()
            )
            job_metadata = (job.extra_metadata or {}) if job else {}
            learning_status = job_metadata.get("learning_status")
            learning_block_reason = job_metadata.get("learning_block_reason")
            # Old jobs can say completed even when the recorded provider was fake.
            if learning_status == "completed" and not learning_block_reason:
                providers = db.query(AgentDecision.provider).filter_by(game_id=game_id).distinct()
                learning_block_reason = provider_block_reason(provider for (provider,) in providers)
                if learning_block_reason:
                    learning_status = "blocked"
            gaps = trace_gaps(game_id, db) if game.status == "finished" else 0
            if gaps:
                learning_status = "blocked"
            elif review and not review.publish_allowed:
                learning_status = "blocked" if learning_status == "blocked" else "ineligible"
            elif not learning_status and job:
                learning_status = "unknown" if job.status == "completed" else job.status
            issues = (review.validation_result or {}).get("issues", []) if review else []
            fallback_count = sum(
                int(issue.get("location", {}).get("count", 0))
                for issue in issues
                if issue.get("issue_type") == "fallback_used"
            )
            job_view = {
                "status": job.status if job else "not_scheduled",
                "attempts": int(job.attempts or 0) if job else 0,
                "max_attempts": int(job.max_attempts or 0) if job else 0,
                "last_error": str(job.last_error or "") if job else "",
                "retry_at": job.retry_at.isoformat() + "Z" if job and job.retry_at else None,
                "started_at": job.started_at.isoformat() if job and job.started_at else None,
                "finished_at": job.finished_at.isoformat() if job and job.finished_at else None,
            }
            return {
                "match_id": game_id,
                "match_status": str(game.status or ""),
                "job": job_view,
                "decision_count": int(decision_count),
                "evaluated_decision_count": int(evaluated_count),
                "evaluation_coverage": round(evaluated_count / decision_count, 4) if decision_count else 0.0,
                "average_score": round(float(average_score), 4) if average_score is not None else None,
                "highlight_count": int(highlight_count),
                "mistake_count": int(mistake_count),
                "review_status": str(review.status) if review else None,
                "trace_gaps": gaps,
                "scoring_tiers": tiers,
                "evaluator_versions": versions,
                "learning_status": learning_status or "pending",
                "learning_block_reason": learning_block_reason,
                "fallback_count": fallback_count,
                "strategy_counts": {str(status): int(count) for status, count in strategy_rows},
                "debate_quality": {
                    "scored_turns": len(dialogue_scores),
                    "challenges": sum(item.get("mode") == "challenge" for item in dialogue_scores),
                    "replies": sum(item.get("mode") == "reply" for item in dialogue_scores),
                    "anchored_challenges": sum(bool(item.get("specific_anchor")) for item in challenge_scores),
                    "direct_replies": sum(bool(item.get("direct_answer")) for item in reply_scores),
                    "updated_replies": sum(bool(item.get("position_update")) for item in reply_scores),
                    "mean_score": round(sum(float(item["score"]) for item in dialogue_scores) / len(dialogue_scores), 4)
                    if dialogue_scores
                    else 0.0,
                    "mean_challenge_score": round(
                        sum(float(item["score"]) for item in challenge_scores) / len(challenge_scores), 4
                    )
                    if challenge_scores
                    else 0.0,
                    "mean_reply_score": round(sum(float(item["score"]) for item in reply_scores) / len(reply_scores), 4)
                    if reply_scores
                    else 0.0,
                    "challenge_skill_loads": skill_load_count,
                    "skill_scored_turns": len(skill_scores),
                    "skill_mean_score": round(sum(skill_scores) / len(skill_scores), 4) if skill_scores else 0.0,
                    "other_dialogue_mean_score": round(sum(other_dialogue_scores) / len(other_dialogue_scores), 4)
                    if other_dialogue_scores
                    else 0.0,
                },
            }

    def list_decisions(self, game_id: str, *, limit: int, offset: int) -> list[dict[str, Any]]:
        with SessionLocal() as db:
            rows = (
                db.query(AgentDecision)
                .filter(AgentDecision.game_id == game_id)
                .order_by(AgentDecision.day, AgentDecision.created_at, AgentDecision.id)
                .offset(offset)
                .limit(limit)
                .all()
            )
            return [
                {
                    "id": row.id,
                    "player_id": row.player_id,
                    "day": int(row.day or 0),
                    "phase": str(row.phase or ""),
                    "action_type": str((row.parsed_action or {}).get("action_type", "")),
                    "is_valid": bool(row.is_valid),
                    "error_type": row.error_type,
                    "latency_ms": row.latency_ms,
                    "prompt_tokens": row.prompt_tokens,
                    "completion_tokens": row.completion_tokens,
                    "model_name": row.model_name,
                    "provider": row.provider,
                    "created_at": row.created_at.isoformat() if row.created_at else None,
                }
                for row in rows
            ]

    def list_evaluations(self, game_id: str, *, limit: int, offset: int) -> list[dict[str, Any]]:
        with SessionLocal() as db:
            rows = (
                _latest_scores(db, game_id)
                .order_by(DecisionEvaluation.day, DecisionEvaluation.created_at, DecisionEvaluation.id)
                .offset(offset)
                .limit(limit)
                .all()
            )
            return [
                {
                    "id": row.id,
                    "decision_id": row.decision_id,
                    "player_id": row.player_id,
                    "day": int(row.day or 0),
                    "phase": str(row.phase or ""),
                    "action_type": str(row.action_type or ""),
                    "role": str(row.role or ""),
                    "correctness": float(row.correctness or 0.0),
                    "reasoning_quality": float(row.reasoning_quality or 0.0),
                    "timeliness": float(row.timeliness or 0.0),
                    "impact": float(row.impact or 0.0),
                    "overall_score": float(row.overall_score or 0.0),
                    "scoring_tier": str(row.scoring_tier or "deterministic"),
                    "evidence": list(row.evidence or []),
                    "alternative": str(row.alternative or ""),
                    "is_highlight": bool(row.is_highlight),
                    "is_mistake": bool(row.is_mistake),
                    "evaluator_version": str(row.evaluator_version or ""),
                    "evaluator_model": row.evaluator_model,
                    "metadata": row.extra_metadata or {},
                }
                for row in rows
            ]

    def list_strategies(
        self,
        *,
        status: str | None,
        role: str | None,
        limit: int,
        offset: int,
    ) -> list[dict[str, Any]]:
        with SessionLocal() as db:
            query = db.query(StrategyKnowledgeDoc)
            if status:
                query = query.filter(StrategyKnowledgeDoc.status == status)
            if role:
                query = query.filter(StrategyKnowledgeDoc.role == role)
            rows = query.order_by(StrategyKnowledgeDoc.created_at.desc()).offset(offset).limit(limit).all()
            return [self._strategy_to_dict(row) for row in rows]

    def get_strategy(self, strategy_id: str) -> dict[str, Any] | None:
        with SessionLocal() as db:
            row = db.query(StrategyKnowledgeDoc).filter(StrategyKnowledgeDoc.id == strategy_id).first()
            return self._strategy_to_dict(row) if row else None

    def retry(self, game_id: str, *, actor_id: str) -> dict[str, Any] | None:
        with write_transaction(SessionLocal) as db:
            game = db.query(Game).filter(Game.id == game_id).with_for_update().first()
            if game is None or game.status != "finished":
                return None
            row = db.query(TrackCPostGameJob).filter(TrackCPostGameJob.game_id == game_id).with_for_update().first()
            if row is None:
                row = TrackCPostGameJob(game_id=game_id)
                db.add(row)
            elif row.status == "running":
                return {"match_id": game_id, "status": "running", "requested_by": actor_id}
            elif row.status == "pending":
                return {"match_id": game_id, "status": "pending", "requested_by": actor_id}
            row.status = "pending"
            row.retry_at = None
            row.claim_token = None
            row.attempts = 0
            row.last_error = ""
            row.locked_at = None
            row.finished_at = None
            row.extra_metadata = {
                **(row.extra_metadata or {}),
                "learning_status": "pending",
                "retry_requested_by": actor_id,
            }
            return {"match_id": game_id, "status": "pending", "requested_by": actor_id}

    @staticmethod
    def _strategy_to_dict(row: StrategyKnowledgeDoc) -> dict[str, Any]:
        return {
            "id": row.id,
            "doc_type": row.doc_type,
            "role": row.role,
            "phase": row.phase or "",
            "status": row.status or "candidate",
            "maturity": row.maturity or "raw",
            "situation_pattern": row.situation_pattern or "",
            "recommended_action": row.recommended_action or "",
            "avoid_action": row.avoid_action,
            "source_count": len(set(row.source_report_ids or [])),
            "rationale": row.rationale or "",
            "quality_score": float(row.quality_score or 0.0),
            "confidence": float(row.confidence or 0.0),
            "confidence_tier": row.confidence_tier or "L3_strategic",
            "source_game_id": row.source_game_id,
            "source_decision_id": row.source_decision_id,
            "doc_version": row.doc_version or "v1",
            "created_at": row.created_at.isoformat() if row.created_at else None,
        }
