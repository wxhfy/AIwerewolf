"""Post-game Track B→C pipeline: score decisions → extract lessons → store.

Called from the engine after game end with access to ground truth
(true roles/alignments) for accurate per-step scoring.
"""

from __future__ import annotations

import logging
from collections import defaultdict
from collections import deque
from typing import Any

from backend.domains.werewolf.lessons import advice_for
from backend.engine.models import EventType
from backend.eval.per_step_scorer import DecisionScore
from backend.eval.per_step_scorer import PlayerReviewReport
from backend.eval.per_step_scorer import ScoredStep
from backend.eval.speech_signals import speech_signals

logger = logging.getLogger(__name__)


def run_post_game_scoring(
    game_state: Any, game_id: str, *, return_details: bool = False, allow_learning: bool = False
) -> int | dict[str, int]:
    """Score all decisions and extract knowledge after game end.

    Has access to ground truth (true roles/alignments from game_state)
    for accurate deterministic scoring.

    Returns number of knowledge lessons stored.
    """
    try:
        from backend.application.analysis.repository import AnalysisRepository
        from backend.db.database import SessionLocal
        from backend.db.models import AgentDecision
        from backend.eval.knowledge_abstractor import KnowledgeAbstractor
        from backend.eval.knowledge_abstractor import store_lessons_to_db
        from backend.eval.per_step_scorer import PerStepScorer
        from backend.llm import create_client
    except ImportError as e:
        logger.warning(f"Post-game scoring skipped (import error): {e}")
        return {"decisions_scored": 0, "lessons_stored": 0, "promoted_count": 0} if return_details else 0

    # 1. Build ground-truth state dict from game state
    state_dict = _build_state_dict(game_state)
    if not state_dict["players"]:
        return {"decisions_scored": 0, "lessons_stored": 0, "promoted_count": 0} if return_details else 0

    # 2. Read decisions from agent_decisions table
    db = SessionLocal()
    try:
        decisions = (
            db.query(AgentDecision)
            .filter(AgentDecision.game_id == game_id)
            .order_by(AgentDecision.day, AgentDecision.created_at, AgentDecision.id)
            .all()
        )
    finally:
        db.close()

    if not decisions:
        logger.info(f"No decisions found for game {game_id}, skipping scoring")
        return {"decisions_scored": 0, "lessons_stored": 0, "promoted_count": 0} if return_details else 0

    # 3. Build decision dicts for scoring
    decision_dicts = build_scoring_inputs(decisions, game_state)

    # 4. Build speech_acts from decisions (rule-based, no LLM)
    speech_acts = build_speech_acts_from_decisions(decision_dicts)
    logger.info(f"Speech acts extracted: {len(speech_acts)} from {len(decision_dicts)} decisions")

    # 5. Try to create LLM client for Tier 2/3 scoring
    llm_client = None
    light_llm = False
    heavy_llm = False
    try:
        llm_client = create_client() if allow_learning else None
        if llm_client is not None and getattr(llm_client, "available", True):
            light_llm = True
            heavy_llm = True
            logger.info(
                "Post-game scoring tiers: Tier1=deterministic, Tier2=light_llm (enabled), Tier3=heavy_llm (enabled)"
            )
        else:
            logger.warning("Tier 2/3 disabled: LLM client unavailable: %s", getattr(llm_client, "provider", "unknown"))
            logger.warning(
                "Post-game scoring tiers: Tier1=deterministic, Tier2=light_llm (disabled), Tier3=heavy_llm (disabled)"
            )
    except Exception as e:
        logger.warning(f"Tier 2/3 disabled: LLM client unavailable: {e}")
        logger.warning(
            "Post-game scoring tiers: Tier1=deterministic, Tier2=light_llm (disabled), Tier3=heavy_llm (disabled)"
        )

    # 6. Run PerStepScorer
    scorer = PerStepScorer(llm_client=llm_client)
    if not light_llm:
        scorer._tiers_disabled = True  # signal for downstream consumers
    scores = scorer.score_all(decision_dicts, state_dict, speech_acts, light_llm=light_llm, heavy_llm=heavy_llm)

    tier_counts = scorer.tally_tiers(scores)
    logger.info(f"Post-game scoring for {game_id}: {tier_counts}, {len(scores)} decisions")

    # Track B is durable and idempotent. Strategy extraction may be skipped on
    # retries, but every decision score remains queryable and versioned.
    evaluator_model = None
    if llm_client is not None:
        evaluator_model = (
            str(
                getattr(llm_client, "model", None)
                or getattr(llm_client, "model_name", None)
                or getattr(llm_client, "provider", None)
                or ""
            )
            or None
        )
    decisions_scored = AnalysisRepository().save_decision_scores(
        game_id,
        scores,
        evaluator_model=evaluator_model,
    )

    if not allow_learning:
        logger.info("Track C skipped after review rejection: %s", game_id)
        if return_details:
            return {"decisions_scored": decisions_scored, "lessons_stored": 0, "promoted_count": 0}
        return 0

    # 7. Build ScoredStep objects per player
    reviews = build_learning_reviews(game_id, scores, decision_dicts)

    # 8. Run KnowledgeAbstractor
    abstractor = KnowledgeAbstractor()
    by_role_lessons = abstractor.abstract_from_game(reviews)
    all_lessons = []
    for lessons in by_role_lessons.values():
        all_lessons.extend(lessons)

    if not all_lessons:
        if return_details:
            return {"decisions_scored": decisions_scored, "lessons_stored": 0, "promoted_count": 0}
        return 0

    # 9. Store lessons as candidate docs
    stored = store_lessons_to_db(all_lessons)
    logger.info(f"Post-game knowledge: {stored} lessons stored for game {game_id}")

    # Promote only curated advice supported by this match. Global maintenance is an explicit operation.
    promoted = AnalysisRepository().promote_advice(game_id)

    if return_details:
        return {
            "decisions_scored": decisions_scored,
            "lessons_stored": int(stored or 0),
            "promoted_count": int(promoted or 0),
        }
    return stored


def build_learning_reviews(
    game_id: str, scores: list[DecisionScore], decision_dicts: list[dict]
) -> list[PlayerReviewReport]:
    """Preserve audit scores while excluding interventions and ambiguous evidence from learning."""
    by_player: dict[str, list[ScoredStep]] = defaultdict(list)
    by_id = {item["id"]: item for item in decision_dicts}
    for s in scores:
        d = by_id[s.decision_id]
        if s.metadata.get("learning_block_reason"):
            continue
        step_type = "speech" if s.action_type in {"talk", "speech"} else _phase_to_step_type(s.phase)
        advice = advice_for(s.phase, s.role, d["action_type"])
        if not advice or s.scoring_tier == "deterministic_generic":
            continue
        by_player[s.player_id].append(
            ScoredStep(
                step_id=s.decision_id,
                step_type=step_type,
                day=s.day,
                phase=s.phase,
                role=s.role,
                step_score=s.overall_score,
                scoring_tier=s.scoring_tier,
                action_summary=advice,
                is_highlight=s.overall_score >= 0.75,
                is_mistake=s.overall_score <= 0.30,
                mistake_type=_infer_mistake_type(s, d),
                lesson_abstract=advice,
                lesson_tags=[s.role, step_type, "advice-v2"],
                evidence_event_ids=s.metadata.get("evidence_event_ids", []),
            )
        )

    reviews: list[PlayerReviewReport] = []
    for player_id, steps in by_player.items():
        role = steps[0].role
        reviews.append(
            PlayerReviewReport(
                game_id=game_id,
                player_id=player_id,
                role=role,
                scored_steps=steps,
            )
        )

    return reviews


def _intervention(row: Any, action: dict) -> str:
    if not row.is_valid:
        return "invalid_decision"
    metadata = action.get("metadata") or {}
    for key in (
        "policy_overridden",
        "fallback_used",
        "fallback",
        "safe_degradation_used",
        "speech_rewritten",
        "speech_repetition_repaired",
    ):
        if metadata.get(key):
            return key
    if metadata.get("source") == "fallback":
        return "fallback"
    if metadata.get("model_backed") is False:
        return "non_model"
    return ""


def build_scoring_inputs(rows: list[Any], state: Any) -> list[dict]:
    """Join persisted actions to public events exactly once, including a second PK ballot."""
    players = {p.id: p for p in state.players}
    events = defaultdict(deque)
    for event in sorted(state.events, key=lambda e: e.seq):
        payload = event.payload
        key = (event.day, event.phase.value)
        if event.type == EventType.NIGHT_ACTION and payload.get("actor_id"):
            events[*key, payload["actor_id"], payload.get("action_type")].append(event)
        elif event.visibility != "public":
            continue
        elif event.type == EventType.VOTE_CAST:
            events[*key, payload.get("voter_id"), "vote"].append(event)
        elif event.type == EventType.CHAT_MESSAGE:
            events[*key, payload.get("actor_id"), "talk"].append(event)
        elif event.type == EventType.HUNTER_SHOT:
            events[*key, payload.get("hunter_id"), "shoot"].append(event)
    inputs = []
    for row in rows:
        action = row.parsed_action or {}
        pid = row.player_id
        player = players.get(pid)
        view = row.observation or {}
        if view.get("player_id") != pid:
            view = {}
        phase = str(row.phase or "")
        day = int(row.day or 0)
        action_type = str(action.get("action_type") or "")
        target = str(action.get("target_id") or "")
        reason = _intervention(row, action)
        evidence = {}
        # TRANSFER_BADGE reuses the vote action but produces a system message.
        ballot = phase in {"DAY_VOTE", "DAY_BADGE_ELECTION"}
        speech = action_type in {"talk", "speech"}
        skill = action_type in {"attack", "guard", "divine", "witch_save", "witch_poison", "shoot"}
        if ballot or speech or skill:
            queue = events[day, phase, pid, "talk" if speech else action_type]
            # A ballot already observed belongs to an earlier round.
            seen = max((e.get("seq") or 0 for e in (view.get("public_events") or [])), default=0)
            while queue and seen and queue[0].seq <= seen:
                queue.popleft()
            event = queue.popleft() if queue else None
            field = "speech" if speech else "target_id"
            if event is None or not action.get(field) or event.payload.get(field) != action.get(field):
                reason = "unmatched_vote" if ballot else "unmatched_speech" if speech else "unmatched_action"
            else:
                # Keep event references for audit only. Private payloads never enter advice.
                evidence["evidence_event_ids"] = [event.id]
                if ballot:
                    evidence["vote_weight"] = 1.5 if event.payload.get("vote_weight") == 1.5 else 1.0
                    evidence["is_pk_vote"] = bool(event.payload.get("is_pk_vote"))
                if event.payload.get("agent_fallback"):
                    reason = reason or "fallback"
        if reason:
            evidence["learning_block_reason"] = reason
        inputs.append(
            {
                "id": str(row.id or ""),
                "player_id": pid,
                "player_name": player.name if player else "",
                "player_role": player.role.value if player else "",
                "day": day,
                "phase": phase,
                "observation": view,
                "action_type": action_type,
                "target_id": target,
                "raw_text": str(
                    (action.get("speech") if action_type in {"talk", "speech"} else action.get("reasoning")) or ""
                ),
                **evidence,
            }
        )
    return inputs


def build_speech_acts_from_decisions(decision_dicts: list[dict]) -> list[dict]:
    """Use only ballot facts available to the speaker when the decision was made."""
    acts = []
    for decision in decision_dicts:
        phase = decision.get("phase", "")
        text = decision.get("raw_text", "")
        if not text.strip() or (
            decision.get("action_type") not in {"talk", "speech"} and "SPEECH" not in phase and "TALK" not in phase
        ):
            continue
        actor = decision.get("player_id", "")
        view = decision.get("observation") or {}
        if view.get("player_id") != actor:
            view = {}
        ballots = {}
        for event in view.get("public_events") or []:
            if (
                event.get("type") == EventType.VOTE_CAST.value
                and event.get("visibility") == "public"
                and event.get("id")
            ):
                payload = event.get("payload") or {}
                ballots[payload.get("voter_id"), payload.get("target_id")] = event["id"]
        acts.append(
            {
                "decision_id": decision.get("id"),
                "player_id": actor,
                "day": decision.get("day", 0),
                "phase": phase,
                **speech_signals(text, actor, view.get("players") or [], ballots),
                "raw_text_snippet": text[:100],
            }
        )
    return acts


# ---- helpers ----


def _build_state_dict(game_state: Any) -> dict:
    players = []
    for p in getattr(game_state, "players", []):
        role = getattr(p, "role", None)
        alignment = getattr(p, "alignment", None)
        players.append(
            {
                "id": getattr(p, "id", ""),
                "name": getattr(p, "name", ""),
                "role": role.value if hasattr(role, "value") else str(role or ""),
                "alignment": alignment.value if hasattr(alignment, "value") else str(alignment or ""),
                "alive": getattr(p, "alive", True),
            }
        )
    return {"players": players}


def _phase_to_step_type(phase: str) -> str:
    if "SPEECH" in phase or "TALK" in phase or "LAST_WORDS" in phase:
        return "speech"
    if "VOTE" in phase or "BADGE" in phase:
        return "vote"
    return "night_action"


def _infer_mistake_type(score: Any, decision: dict) -> str:
    """Infer mistake type from scoring evidence and decision context."""
    correct = getattr(score, "correctness", 0.5)
    phase = str(decision.get("phase", ""))
    str(decision.get("action_type", ""))
    raw = str(decision.get("raw_text", ""))
    if correct < 0.2 and "VOTE" in phase:
        return "wrong_vote"
    if correct < 0.3 and "SPEECH" in phase and len(raw) < 30:
        return "empty_speech"
    if correct < 0.3 and "NIGHT" in phase:
        return "bad_target"
    return ""
