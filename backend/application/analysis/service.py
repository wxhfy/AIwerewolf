from __future__ import annotations

import logging
import time
from typing import Any

from backend.core.telemetry import emit
from backend.db.analysis_claim import analysis_claim
from backend.eval.post_game import run_post_game_scoring
from backend.infrastructure.persistence.analysis_jobs import claim_track_c_post_game_job
from backend.infrastructure.persistence.analysis_jobs import complete_track_c_post_game_job
from backend.infrastructure.persistence.analysis_jobs import fail_track_c_post_game_job
from backend.infrastructure.persistence.knowledge import provider_block_reason
from backend.infrastructure.persistence.reviews import build_post_game_state_from_db
from backend.infrastructure.persistence.reviews import save_post_game_artifacts
from backend.infrastructure.persistence.reviews import trace_gaps

from .reflection import run_agent_reflections

logger = logging.getLogger(__name__)


class PostGameAnalysisService:
    """Execute one durable Track B/C job outside the API and Match Worker."""

    def execute(self, game_id: str, *, stale_after_seconds: int = 900) -> dict[str, Any] | None:
        job = claim_track_c_post_game_job(game_id, stale_after_seconds=stale_after_seconds)
        if job is None:
            return None
        started = time.perf_counter()
        emit("analysis.claimed", match_id=game_id, attempt=job.get("attempts"))
        token = job["claim_token"]
        try:
            with analysis_claim(game_id, token, stale_after_seconds):
                state = build_post_game_state_from_db(game_id)
                if state is None:
                    fail_track_c_post_game_job(
                        game_id,
                        "StateRebuildError",
                        claim_token=token,
                        retryable=False,
                        metadata={"stage": "state_rebuild"},
                    )
                    return None
                report = save_post_game_artifacts(state)
                gaps = trace_gaps(game_id)
                approved = (
                    not gaps
                    and report["status"] == "approved"
                    and report["validation_result"].get("publish_allowed") is True
                )
                # Provider is captured by the executed decisions, so changing the
                # worker's current environment cannot turn a simulation into a source.
                provider_block = provider_block_reason(record.provider for record in state.decision_records)
                allow_learning = approved and not provider_block
                result = run_post_game_scoring(state, game_id, return_details=True, allow_learning=allow_learning)
                reflection_docs = run_agent_reflections(state) if allow_learning else 0
            details = result if isinstance(result, dict) else {"lessons_stored": int(result or 0)}
            completed = complete_track_c_post_game_job(
                game_id,
                claim_token=token,
                lessons_stored=int(details.get("lessons_stored", 0)),
                advice_docs=details.get("advice_docs"),
                promoted_count=int(details.get("promoted_count", 0)),
                metadata={
                    "stage": "track_b_track_c",
                    "decisions_scored": int(details.get("decisions_scored", 0)),
                    "reflection_docs": int(reflection_docs),
                    "trace_gaps": gaps,
                    "learning_status": "completed" if allow_learning else "blocked",
                    "learning_block_reason": provider_block,
                },
            )
        except Exception as exc:
            emit("analysis.failed", match_id=game_id, attempt=job.get("attempts"))
            fail_track_c_post_game_job(
                game_id,
                type(exc).__name__,
                claim_token=token,
                retryable=True,
                metadata={"stage": "track_b_track_c"},
            )
            raise
        if completed:
            emit(
                "analysis.completed",
                match_id=game_id,
                count=details.get("decisions_scored", 0),
                status="approved" if allow_learning else "blocked",
                elapsed_ms=round((time.perf_counter() - started) * 1000),
            )
        return completed
