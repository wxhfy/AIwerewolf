"""Read-only Track B/C acceptance check for finished SQLite matches.

Run: python scripts/audit_decisions.py --sqlite PATH --match-id MATCH_A MATCH_B
Exit 0 for consistent rule replay, 1 for audit discrepancies, 2 for input errors.
No LLM or application database session is created. Results contain aggregates only.
"""

from __future__ import annotations

import argparse
import json
import math
import sqlite3
import sys
from collections import Counter
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace

if __package__ in {None, ""}:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from backend.domains.werewolf.lessons import AUDIT_ONLY
from backend.engine.models import EventType
from backend.engine.models import GameState
from backend.eval.per_step_scorer import PerStepScorer
from backend.eval.post_game import _build_state_dict
from backend.eval.post_game import build_learning_reviews
from backend.eval.post_game import build_scoring_inputs
from backend.eval.post_game import build_speech_acts_from_decisions
from backend.eval.track_b import _compute_per_step_scores


def _load(db: sqlite3.Connection, mid: str) -> GameState:
    snapshot = db.execute(
        """SELECT s.truth_state FROM game_snapshots s JOIN games g ON g.id=s.game_id
           WHERE g.status='finished' AND g.id=? ORDER BY s.seq DESC LIMIT 1""",
        (mid,),
    ).fetchone()
    if not snapshot:
        raise ValueError("Missing final snapshot")
    state = GameState.from_moderator_snapshot(json.loads(snapshot[0]))
    if state.id != mid or not state.players:
        raise ValueError("Incomplete or mismatched snapshot")
    records = []
    for row in db.execute(
        """SELECT id, day, phase, player_id, observation, parsed_action, is_valid
           FROM agent_decisions WHERE game_id=? ORDER BY day, created_at, id""",
        (mid,),
    ):
        fields = dict(row)
        for name in ("observation", "parsed_action"):
            fields[name] = json.loads(fields[name] or "{}")
        records.append(SimpleNamespace(**fields))
    if not records or len({record.id for record in records}) != len(records):
        raise ValueError("Missing or duplicate decisions")
    state.decision_records = records
    return state


def _job_counts(db: sqlite3.Connection, mid: str, jobs: Counter) -> None:
    # These are historical job counters, not counts of retrieved or applied tips.
    row = db.execute(
        """SELECT j.status, j.metadata, j.lessons_stored, j.promoted_count,
                  r.status AS review_status, r.publish_allowed
           FROM track_c_post_game_jobs j LEFT JOIN published_reviews r ON r.game_id=j.game_id
           WHERE j.game_id=?""",
        (mid,),
    ).fetchone()
    if not row:
        jobs["missing"] += 1
        return
    if row["status"] != "completed":
        jobs["incomplete"] += 1
        return
    jobs["lessons_stored"] += int(row["lessons_stored"] or 0)
    jobs["promoted"] += int(row["promoted_count"] or 0)
    status = (json.loads(row["metadata"] or "{}") or {}).get("learning_status")
    if status not in ("completed", "blocked"):
        jobs["unknown_learning"] += 1
    elif status == "completed" and row["review_status"] == "approved" and row["publish_allowed"] == 1:
        jobs["approved_learning"] += 1
    else:
        jobs["blocked_learning"] += 1


def _kind(decision: dict) -> str | None:
    if decision["phase"] in {"DAY_VOTE", "DAY_BADGE_ELECTION"}:
        return "ballots"
    if decision["action_type"] in {"talk", "speech"}:
        return "speeches"
    if decision["action_type"] in {"divine", "attack", "guard", "witch_save", "witch_poison", "shoot"}:
        return "skills"
    return None


def _matches(group: list, decision: dict, score, kind: str) -> bool:
    # Independently check the event group referenced by the scorer.
    if not group or any(e is None or (e.day, e.phase.value) != (decision["day"], decision["phase"]) for e in group):
        return False
    event = group[0]
    payload = event.payload
    pid = decision["player_id"]
    if kind == "speeches":
        return (
            all(
                part.type == EventType.CHAT_MESSAGE
                and part.visibility == "public"
                and part.payload.get("actor_id") == pid
                and part.payload.get("segment_index", 0) == i
                and part.payload.get("segment_total", 1) == len(group)
                and part.seq == event.seq + i
                for i, part in enumerate(group)
            )
            and "\n".join(e.payload.get("speech", "") for e in group) == decision["raw_text"]
        )
    if len(group) != 1:
        return False
    if payload.get("target_id") != decision["target_id"]:
        return False
    if kind == "skills":
        if decision["action_type"] == "shoot":
            return event.type == EventType.HUNTER_SHOT and payload.get("hunter_id") == pid
        return (
            event.type == EventType.NIGHT_ACTION
            and payload.get("actor_id") == pid
            and payload.get("action_type") == decision["action_type"]
        )
    weight = payload.get("vote_weight", 1.0)
    return (
        event.type == EventType.VOTE_CAST
        and event.visibility == "public"
        and payload.get("voter_id") == pid
        and type(weight) in (int, float)
        and weight in (1, 1.5)
        and score.metadata.get("vote_weight") == weight
        and math.isclose(score.impact, 0.6 * weight)
        and score.metadata.get("is_pk_vote") == bool(payload.get("is_pk_vote"))
    )


def _replay(state: GameState, counts: Counter, pre: Counter) -> None:
    inputs = build_scoring_inputs(state.decision_records, state)
    scores = PerStepScorer().score_all(inputs, _build_state_dict(state), build_speech_acts_from_decisions(inputs))
    report = _compute_per_step_scores(state)
    reported = {r["decision_id"]: r["overall_score"] for r in report}
    counts["report_rows"] += len(report)
    counts["decisions"] += len(inputs)
    events = {e.id: e for e in state.events}
    if len(events) != len(state.events):
        raise ValueError("Duplicate event IDs")
    used = set()
    by_seq = {e.seq: e for e in state.events}
    for event in state.events:
        if (
            event.type == EventType.CHAT_MESSAGE
            and "reply_to_seq" in event.payload
            and not event.payload.get("segment_index")
        ):
            counts["additional_replies"] += 1
        if event.type == EventType.VOTE_CAST and event.visibility == "public":
            counts["public_ballots"] += 1
            counts["weighted_ballots"] += event.payload.get("vote_weight") == 1.5

    reviews = build_learning_reviews(state.id, scores, inputs)
    steps = [step for review in reviews for step in review.scored_steps]
    admitted = {step.step_id for step in steps if AUDIT_ONLY not in step.lesson_tags}
    pre["audit_only_steps"] += sum(AUDIT_ONLY in step.lesson_tags for step in steps)
    pre["eligible_steps"] += len(admitted)
    for record, decision, score in zip(state.decision_records, inputs, scores, strict=True):
        counts["report_agreement"] += record.id == score.decision_id and reported.get(record.id) == score.overall_score
        counts["unverified_views"] += bool(score.metadata.get("view_error"))
        counts["observed_public_ballots"] += sum(
            e.get("type") == "VOTE_CAST" for e in (record.observation.get("public_events") or [])
        )
        counts["badge_transfers"] += decision["phase"] == "BADGE_TRANSFER"
        counts["skips"] += decision["action_type"] == "skip"
        ids = score.metadata.get("evidence_event_ids") or []
        group = [events.get(eid) for eid in ids]
        metadata = (record.parsed_action or {}).get("metadata") or {}
        # Count raw interventions independently of the scorer's exclusion flag.
        if (
            any(
                metadata.get(k)
                for k in (
                    "fallback",
                    "fallback_used",
                    "policy_overridden",
                    "speech_rewritten",
                    "safe_degradation_used",
                    "speech_repetition_repaired",
                    "speech_repetition_detected",
                )
            )
            or metadata.get("source") == "fallback"
            or any(
                e
                and (
                    e.payload.get("agent_fallback")
                    or e.payload.get("agent_speech_rewritten")
                    or e.payload.get("agent_speech_policy_violations")
                )
                for e in group
            )
        ):
            pre["interventions"] += 1
            pre["interventions_excluded"] += record.id not in admitted
        kind = _kind(decision)
        if kind:
            counts[kind] += 1
            if len(ids) == len(set(ids)) and used.isdisjoint(ids) and _matches(group, decision, score, kind):
                used.update(ids)
                counts[kind + "_matched"] += 1
                if kind == "ballots":
                    counts["weighted_matches"] += group[0].payload.get("vote_weight") == 1.5
                    counts["ballot_highlights"] += score.overall_score >= 0.75
                if kind == "speeches":
                    if "reply_to_seq" in group[0].payload:
                        question = by_seq.get(decision.get("reply_to_seq"))
                        dialogue = score.metadata.get("dialogue_quality") or {}
                        if (
                            question
                            and question.type == EventType.CHAT_MESSAGE
                            and question.visibility == "public"
                            and question.day == group[0].day
                            and question.seq < group[0].seq
                            and question.payload.get("actor_id") != decision["player_id"]
                            and dialogue.get("mode") == "reply"
                            and dialogue.get("evidence_event_ids") == [question.id]
                        ):
                            counts["verified_reply_links"] += 1
                    counts["segmented_speeches"] += len(group) > 1
                    counts["grounded_speeches"] += bool(score.metadata.get("grounded_event_ids"))
                    counts["contradicted_speeches"] += bool(score.metadata.get("conflicting_event_ids"))


def audit(path: Path, match_ids: list[str]) -> dict:
    ids = list(dict.fromkeys(match_ids))
    if not ids:
        raise ValueError("Provide at least one match")
    counts = Counter(
        weighted_matches=0,
        weighted_ballots=0,
        public_ballots=0,
        ballot_highlights=0,
        additional_replies=0,
        verified_reply_links=0,
        segmented_speeches=0,
        grounded_speeches=0,
        contradicted_speeches=0,
    )
    pre = Counter(eligible_steps=0, interventions=0, interventions_excluded=0)
    jobs = Counter(
        missing=0,
        incomplete=0,
        approved_learning=0,
        blocked_learning=0,
        unknown_learning=0,
        lessons_stored=0,
        promoted=0,
    )
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA query_only=ON")
        db.execute("BEGIN")  # One consistent read transaction even if a live worker progresses.
        for mid in ids:
            _replay(_load(db, mid), counts, pre)
            _job_counts(db, mid, jobs)

    coverage = {}
    for kind in ("ballots", "speeches", "skills"):
        total, matched = counts.pop(kind, 0), counts.pop(kind + "_matched", 0)
        coverage[kind] = {"decisions": total, "matched": matched, "rate": round(matched / total, 6) if total else None}
    passed = (
        counts["report_agreement"] == counts["decisions"] == counts["report_rows"]
        and counts["unverified_views"] == 0
        and counts["additional_replies"] == counts["verified_reply_links"]
        and counts["weighted_ballots"] == counts["weighted_matches"]
        and counts["public_ballots"] == coverage["ballots"]["matched"]
        and all(c["decisions"] == c["matched"] for c in coverage.values())
        and pre["interventions"] == pre["interventions_excluded"]
    )
    return {
        "matches": len(ids),
        "replay_passed": passed,
        "rule_replay": {**counts, "coverage": coverage},
        "before_review": dict(pre),
        "recorded_jobs": {**jobs, "subsequent_uses": None},
    }


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--sqlite", required=True, type=Path, help="Local SQLite database (read only)")
    parser.add_argument("--match-id", required=True, nargs="+", action="extend", help="One or more finished match IDs")
    args = parser.parse_args(argv)
    try:
        result = audit(args.sqlite, args.match_id)
    except (sqlite3.Error, OSError, ValueError, TypeError, LookupError, AttributeError, OverflowError, RecursionError):
        # Exception details may contain IDs, role values or player text from a malformed trace.
        print("Cannot audit input. Check the database schema, finished matches and snapshot data.", file=sys.stderr)
        return 2
    print(json.dumps(result, ensure_ascii=False, sort_keys=True, indent=2))
    return 0 if result["replay_passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
