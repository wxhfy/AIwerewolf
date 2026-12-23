"""Post-game audit only. Never send hidden alignment, checks or aggregate results to live actors."""

from collections import Counter
from collections import defaultdict

from backend.agent_memory.speech import SpeechInterpreter
from backend.agent_memory.speech import is_seer_report
from backend.engine.models import Alignment
from backend.engine.models import EventType
from backend.engine.models import GameState
from backend.engine.models import Phase
from backend.engine.models import Role


def village_exchange(state: GameState) -> dict[str, int]:
    """Link direct public declarations to earlier checks and *subsequent* primary ballots.

    Only player/target/result agreement is measured, not truthfulness of the claimed
    night, persuasion or intent. Repeated segments and runoff votes do not inflate it.
    """
    players = [{"seat": p.seat, "id": p.id, "name": p.name} for p in state.players]
    alive = {p.id for p in state.players}
    seers = {p.id for p in state.players if p.role == Role.SEER}
    wolves = {p.id for p in state.players if p.alignment == Alignment.WOLF}
    interpreter = SpeechInterpreter()
    checks = {}
    red = defaultdict(set)
    chances, disclosures, reports, ballots, replies = set(), set(), set(), set(), set()
    for event in sorted(state.events, key=lambda e: e.seq):
        data, day = event.payload, event.day
        if event.type == EventType.PLAYER_DIED:
            alive.discard(data["player_id"])
        if event.type == EventType.PRIVATE_INFO and data.get("kind") == "seer_result":
            if event.visibility == "private" and len(event.visible_to) == 1 and event.visible_to[0] in seers:
                checks[event.visible_to[0], data["target_id"]] = data["is_wolf"]
        if event.visibility != "public":
            continue
        if event.type == EventType.VOTE_CAST and event.phase == Phase.DAY_VOTE:
            voter = data["voter_id"]
            if (
                not data.get("is_pk_vote")
                and not data.get("agent_fallback")
                and voter in alive - seers - wolves
                and red[day] & alive
            ):
                ballots.add((day, voter, data["target_id"] in red[day]))
        if event.type != EventType.CHAT_MESSAGE or event.phase not in {
            Phase.DAY_BADGE_SPEECH,
            Phase.DAY_SPEECH,
            Phase.DAY_SHERIFF_CLOSING,
        }:
            continue
        actor = data["actor_id"]
        if actor not in alive:
            continue
        if data.get("reply_to_seq"):
            replies.add((day, actor, data["reply_to_seq"]))
        if actor in seers and any(a == actor and t in alive and wolf for (a, t), wolf in checks.items()):
            chances.add(day)
        if actor not in seers | wolves:
            continue
        parsed = interpreter.interpret(
            event_id=event.id,
            event_seq=event.seq,
            speaker_id=actor,
            speech=data["speech"],
            players=players,
            existing_claims=[],
        )
        for claim in parsed.claims:
            if not is_seer_report(claim) or claim.target_id not in alive:
                continue
            target = claim.target_id
            if actor in wolves:
                label = "wolf_reports"
            elif checks.get((actor, target)) is (claim.value == "wolf"):
                label = "matched_reports"
                if claim.value == "wolf":
                    red[day].add(target)
                    disclosures.add(day)
            else:
                label = "unmatched_reports"
            reports.add((day, actor, target, claim.value, label))
    counts = Counter(r[-1] for r in reports)
    return {
        **_seer_pipeline(state, seers),
        **_vote_pipeline(state, seers, wolves),
        "live_red_days": len(chances),
        "red_report_days": len(disclosures),
        "matched_reports": counts["matched_reports"],
        "unmatched_reports": counts["unmatched_reports"],
        "wolf_reports": counts["wolf_reports"],
        "replies": len(replies),
        "other_good_ballots": len(ballots),
        "matching_ballots": sum(matched for _, _, matched in ballots),
    }


def _seer_pipeline(state, seers):
    """Fixed keys only, including missing receipts. Never aggregate arbitrary model labels."""
    labels = {
        "delivery": ("offered", "own_check_only", "unavailable"),
        "initial": ("report_intent", "hold_intent", "direct_report", "check_language", "ordinary", "invalid"),
        "final": ("direct_report", "check_language", "ordinary"),
    }
    flags = ("truncated", "rewritten", "fallback")
    failures = ("truncated", "invalid_json", "ambiguous_intent", "bad_action", "transport")
    counts = {f"{key}_{value}": 0 for key, values in labels.items() for value in values}
    counts.update(dict.fromkeys((*flags, "seer_turns", "trace_unverified"), 0))
    counts.update(dict.fromkeys((f"invalid_{name}" for name in (*failures, "unknown")), 0))
    for row in state.decision_records:
        if row.player_id not in seers or row.phase != "DAY_SPEECH" or row.request != "TALK":
            continue
        counts["seer_turns"] += 1
        trace = row.metadata.get("seer_speech")
        if (
            not isinstance(trace, dict)
            or any(trace.get(k) not in values for k, values in labels.items())
            or not all(type(trace.get(k)) is bool for k in flags)
        ):
            counts["trace_unverified"] += 1
            continue
        if trace["initial"] == "invalid":
            failure = row.metadata.get("seer_invalid_kind")
            counts["invalid_" + (failure if failure in failures else "unknown")] += 1
        for key in labels:
            counts[f"{key}_{trace[key]}"] += 1
        for key in flags:
            counts[key] += trace[key]
    return counts


def _vote_pipeline(state, seers, wolves):
    """同一玩家的首轮和加赛票先按事件配对，再排除无回执、修复、改投和模拟决策。"""
    from backend.eval.post_game import build_scoring_inputs
    from backend.eval.provenance import intervention_reason
    from backend.eval.provenance import model_decision

    modes = ("challenge", "weigh", "concentrate", "protect")
    choices = ("accused", "claimant", "cleared", "other")
    counts = {f"{mode}_{key}": 0 for mode in modes for key in ("ballots", "hits", *choices)}
    counts.update(continued_ballots=0, continued_hits=0, excluded_ballots=0)
    votes = [
        r
        for r in state.decision_records
        if r.phase == "DAY_VOTE" and r.request == "VOTE" and r.player_id not in seers | wolves
    ]
    if not any("village_vote" in row.metadata for row in votes):
        return counts
    events = {e.id: e for e in state.events}
    for row, scored in zip(votes, build_scoring_inputs(votes, state), strict=True):
        meta = row.metadata
        if "village_vote" not in meta:
            continue
        receipt = meta["village_vote"]
        evidence = scored.get("evidence_event_ids") or []
        ballot = events[evidence[0]].payload if len(evidence) == 1 else {}
        if (
            not isinstance(receipt, dict)
            or receipt.get("mode") not in modes
            or receipt.get("choice") not in choices
            or type(receipt.get("continued")) is not bool
            or not ballot
            or ballot.get("is_pk_vote")
            or ballot.get("badge_election")
            or ballot.get("agent_fallback")
            or row.fallback_used
            or not model_decision(row.provider, meta)
            or intervention_reason(meta)
            or meta.get("repair_used")
            or meta.get("syntax_recovered")
            or scored.get("learning_block_reason")
        ):
            counts["excluded_ballots"] += 1
            continue
        mode = receipt["mode"]
        hit = ballot["target_id"] in wolves
        counts[mode + "_ballots"] += 1
        counts[mode + "_" + receipt["choice"]] += 1
        counts[mode + "_hits"] += hit
        if receipt["continued"]:
            counts["continued_ballots"] += 1
            counts["continued_hits"] += hit
    return counts
