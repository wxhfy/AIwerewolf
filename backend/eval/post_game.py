"""Post-game Track B→C pipeline: score decisions → extract lessons → store.

Called by the analysis worker after game end with access to ground truth
(true roles/alignments) for accurate per-step scoring.
"""

from __future__ import annotations

import logging
from collections import defaultdict
from collections import deque
from typing import Any

from backend.domains.werewolf.lessons import advice_for
from backend.engine.game import _split_public_speech_segment
from backend.engine.models import EventType
from backend.engine.models import GameEvent
from backend.eval.per_step_scorer import DecisionScore
from backend.eval.per_step_scorer import PlayerReviewReport
from backend.eval.per_step_scorer import ScoredStep
from backend.eval.speech_signals import speech_signals

logger = logging.getLogger(__name__)


def run_post_game_scoring(
    game_state: Any, game_id: str, *, return_details: bool = False, allow_learning: bool = False
) -> int | dict[str, Any]:
    """Score all decisions and extract knowledge after game end.

    Has access to ground truth (true roles/alignments from game_state)
    for accurate deterministic scoring.

    The analysis worker receives prepared documents for its completion transaction.
    Standalone calls return the number stored.
    """
    try:
        from backend.application.analysis.repository import AnalysisRepository
        from backend.db.database import SessionLocal
        from backend.db.models import AgentDecision
        from backend.eval.knowledge_abstractor import KnowledgeAbstractor
        from backend.eval.knowledge_abstractor import lesson_documents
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
        logger.info("Track C skipped because match is ineligible: %s", game_id)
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

    if return_details:
        return {"decisions_scored": decisions_scored, "advice_docs": lesson_documents(all_lessons)}
    return store_lessons_to_db(all_lessons)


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
        dialogue = s.metadata.get("dialogue_quality") if isinstance(s.metadata.get("dialogue_quality"), dict) else {}
        evidence_event_ids = list(s.metadata.get("evidence_event_ids", []))
        if dialogue:
            evidence_event_ids = list(
                dict.fromkeys(evidence_event_ids + list(dialogue.get("evidence_event_ids") or []))
            )
        advice = advice_for(s.phase, s.role, d["action_type"], dialogue_mode=dialogue.get("mode", ""))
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
                lesson_tags=[s.role, step_type, "advice-v2"]
                + ([dialogue["rubric"]] if dialogue.get("rubric") else [])
                + [f"skill:{name}" for name in s.metadata.get("loaded_skills", [])],
                evidence_event_ids=evidence_event_ids,
                quality_signals={
                    "dialogue_quality": dict(s.metadata["dialogue_quality"])
                    if isinstance(s.metadata.get("dialogue_quality"), dict)
                    else {},
                    "reasoning_quality": float(s.reasoning_quality),
                    "overall_score": float(s.overall_score),
                },
                loaded_skills=list(s.metadata.get("loaded_skills") or []),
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
    if metadata.get("model_backed") is False or metadata.get("source") in {"human", "heuristic"}:
        return "non_model"
    return ""


def _speech_turn(queue: deque[GameEvent], action: dict) -> list[GameEvent]:
    """Consume one ordered group. Never consume the next turn to fill a missing part."""
    if not queue:
        return []
    group = [queue.popleft()]
    while queue and queue[0].payload.get("segment_index", 0) != 0:
        group.append(queue.popleft())
    segments = (action.get("metadata") or {}).get("segments")
    sources = segments if isinstance(segments, list) and segments else [action.get("speech") or ""]
    expected = [part for source in sources for part in _split_public_speech_segment(str(source))]
    if len(group) != len(expected) or len({event.id for event in group}) != len(group):
        return []
    for index, event in enumerate(group):
        if (
            event.payload.get("segment_index", 0) != index
            or event.payload.get("segment_total", 1) != len(group)
            or event.payload.get("speech") != expected[index]
            or event.seq != group[0].seq + index
        ):
            return []
    return group


def _verify_view(view: dict, pid: str, ballots: dict[str, GameEvent]) -> str:
    """Validate only facts already visible to this actor. Never fill gaps from the final roster."""
    if not pid or view.get("player_id") != pid:
        return "unverified_view"
    seen = set()
    for item in view.get("public_events") or []:
        event_id = item.get("id")
        ballot = ballots.get(event_id)
        if item.get("type") != EventType.VOTE_CAST.value and ballot is None:
            continue
        payload = item.get("payload") or {}
        if (
            ballot is None
            or event_id in seen
            or item.get("type") != EventType.VOTE_CAST.value
            or item.get("visibility") != "public"
            or item.get("seq") != ballot.seq
            or item.get("day") != ballot.day
            or item.get("phase") != ballot.phase.value
            or any(
                payload.get(key) != ballot.payload.get(key)
                for key in ("voter_id", "target_id", "vote_weight", "badge_election", "is_pk_vote")
            )
        ):
            return "unverified_vote_history"
        seen.add(event_id)
    return ""


def build_scoring_inputs(rows: list[Any], state: Any) -> list[dict]:
    """Join persisted actions to public events exactly once, including a second PK ballot."""
    players = {p.id: p for p in state.players}
    events = defaultdict(deque)
    ballots = {}
    for event in sorted(state.events, key=lambda e: e.seq):
        payload = event.payload
        key = (event.day, event.phase.value)
        if event.type == EventType.NIGHT_ACTION and payload.get("actor_id"):
            events[*key, payload["actor_id"], payload.get("action_type")].append(event)
        elif event.visibility != "public":
            continue
        elif event.type == EventType.VOTE_CAST:
            events[*key, payload.get("voter_id"), "vote"].append(event)
            ballots[event.id] = event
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
        view_error = _verify_view(view, pid, ballots)
        if view_error:
            view = {}
        phase = str(row.phase or "")
        day = int(row.day or 0)
        action_type = str(action.get("action_type") or "")
        target = str(action.get("target_id") or "")
        reason = view_error or _intervention(row, action)
        if player is None or not player.is_ai:
            reason = reason or "non_model"
        text = str(action.get("reasoning") or "")
        evidence = {"view_error": view_error} if view_error else {}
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
            if speech:
                group = _speech_turn(queue, action)
                # Only the text actually shown at the table may reach an evaluator.
                text = "\n".join(e.payload["speech"] for e in group)
            else:
                group = [queue.popleft()] if queue else []
                if group and (not target or group[0].payload.get("target_id") != target):
                    group = []
            if not group:
                reason = "unmatched_vote" if ballot else "unmatched_speech" if speech else "unmatched_action"
            else:
                evidence["evidence_event_ids"] = [e.id for e in group]
                if ballot:
                    payload = group[0].payload
                    weight = payload.get("vote_weight", 1.0)
                    if (
                        type(weight) not in (int, float)
                        or weight not in (1, 1.5)
                        or (phase == "DAY_BADGE_ELECTION" and weight != 1)
                    ):
                        reason = "invalid_vote_weight"
                    else:
                        evidence["vote_weight"] = float(weight)
                    evidence["is_pk_vote"] = bool(payload.get("is_pk_vote"))
                if any(e.payload.get("agent_fallback") for e in group):
                    reason = reason or "fallback"
                if any(e.payload.get("agent_speech_rewritten") for e in group):
                    reason = reason or "speech_rewritten"
                if any(e.payload.get("agent_speech_policy_violations") for e in group):
                    reason = reason or "speech_policy_violation"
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
                "raw_text": text,
                "metadata": action.get("metadata") if isinstance(action.get("metadata"), dict) else {},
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
        ballots = []
        for event in view.get("public_events") or []:
            if (
                event.get("type") == EventType.VOTE_CAST.value
                and event.get("visibility") == "public"
                and event.get("id")
            ):
                ballots.append(event)
        ballots.sort(key=lambda e: e.get("seq") or 0)
        acts.append(
            {
                "decision_id": decision.get("id"),
                "player_id": actor,
                "day": decision.get("day", 0),
                "phase": phase,
                **speech_signals(text, actor, view.get("players") or [], ballots, day=decision.get("day", 0)),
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
