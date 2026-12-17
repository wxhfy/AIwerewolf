"""Aggregate the same Track B public speech evidence for review and paired experiments."""

from __future__ import annotations

from collections import Counter
from statistics import mean
from typing import Any

from backend.domains.werewolf.capabilities import CHALLENGE_SKILL

DISCUSSION_PHASES = ("DAY_BADGE_SPEECH", "DAY_SPEECH", "DAY_PK_SPEECH", "DAY_SHERIFF_CLOSING")


def _mean(values: list[float]) -> float | None:
    return round(mean(values), 4) if values else None


def _loaded(metadata: dict) -> bool:
    return CHALLENGE_SKILL in (metadata.get("loaded_skills") or ())


def _scored(metadata: dict) -> bool:
    metric = metadata.get("dialogue_quality")
    return (
        not metadata.get("learning_block_reason")
        and isinstance(metric, dict)
        and metric.get("mode") in {"challenge", "reply"}
        and type(metric.get("score")) in {float, int}
        and 0 <= metric["score"] <= 1
    )


_REJECTIONS = {
    "unanchored_challenge": "missing_source",
    "ambiguous_challenge": "ambiguous_target",
    "indirect_mention": "indirect_mention",
    "unsubstantiated_reply": "unsupported_reply",
    "echoed_question": "echo",
    "missing_question": "missing_source",
}


def summarize_phase(speeches: list[dict]) -> dict[str, Any]:
    """One metadata object per speech. Preserve zero scores, abstain on missing evidence."""
    eligible = [row for row in speeches if not row.get("learning_block_reason")]
    scored = [row["dialogue_quality"] for row in eligible if _scored(row)]
    checked = [row for row in eligible if _scored(row) and "dialogue_learning_block" in row]
    questions = [item for item in scored if item["mode"] == "challenge"]
    answers = [item for item in scored if item["mode"] == "reply"]
    return {
        "speech_turns": len(speeches),
        "eligible_turns": len(eligible),
        "skill_loads": sum(_loaded(row) for row in speeches),
        "fallback_turns": sum(bool(row.get("fallback_used")) for row in speeches),
        "scored_turns": len(scored),
        "evidence_checked": len(checked),
        "evidence_rejections": dict(
            Counter(
                _REJECTIONS.get(row["dialogue_learning_block"], "other")
                for row in checked
                if row["dialogue_learning_block"] is not None
            )
        ),
        "bystander_turns": sum(
            row.get("dialogue_learning_block") == "indirect_mention" and not _scored(row) for row in eligible
        ),
        "evidence_passed": sum(row["dialogue_learning_block"] is None for row in checked),
        "challenges": len(questions),
        "anchored_challenges": sum(bool(item.get("specific_anchor")) for item in questions),
        "replies": len(answers),
        "direct_replies": sum(bool(item.get("direct_answer")) for item in answers),
        "position_updates": sum(bool(item.get("position_update")) for item in answers),
        "scoring_coverage": round(len(scored) / len(speeches), 4) if speeches else None,
        "mean_dialogue_score": _mean([item["score"] for item in scored]),
        "mean_challenge_score": _mean([item["score"] for item in questions]),
        "mean_reply_score": _mean([item["score"] for item in answers]),
        "mean_topic_overlap": _mean([item["topic_overlap"] for item in answers if "topic_overlap" in item]),
    }


def summarize_discussion(rows: list[tuple[str, str, dict]]) -> dict[str, Any]:
    by_phase: dict[str, list[dict]] = {phase: [] for phase in DISCUSSION_PHASES}
    all_speeches = []
    for phase, action_type, metadata in rows:
        if not isinstance(metadata, dict):
            continue
        if phase in by_phase and action_type in {"talk", "speech"}:
            by_phase[phase].append(metadata)
        elif phase or action_type or not (_loaded(metadata) or _scored(metadata)):
            continue
        # Old rows without a recorded phase stay in the match aggregate only.
        all_speeches.append(metadata)
    total = summarize_phase(all_speeches)
    skill_scores = [row["dialogue_quality"]["score"] for row in all_speeches if _scored(row) and _loaded(row)]
    other_scores = [row["dialogue_quality"]["score"] for row in all_speeches if _scored(row) and not _loaded(row)]
    return {
        "debate_phases": {phase: summarize_phase(items) for phase, items in by_phase.items()},
        # Preserve the numeric fields of the original public summary API.
        "debate_quality": {
            "scored_turns": total["scored_turns"],
            "challenges": total["challenges"],
            "replies": total["replies"],
            "anchored_challenges": total["anchored_challenges"],
            "direct_replies": total["direct_replies"],
            "updated_replies": total["position_updates"],
            "mean_score": total["mean_dialogue_score"] or 0.0,
            "mean_challenge_score": total["mean_challenge_score"] or 0.0,
            "mean_reply_score": total["mean_reply_score"] or 0.0,
            "challenge_skill_loads": total["skill_loads"],
            "skill_scored_turns": len(skill_scores),
            "skill_mean_score": _mean(skill_scores) or 0.0,
            "other_dialogue_mean_score": _mean(other_scores) or 0.0,
        },
    }
