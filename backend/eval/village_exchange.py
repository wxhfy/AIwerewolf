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
    players = [{"seat": p.seat, "id": p.id} for p in state.players]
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
    counts = {f"{key}_{value}": 0 for key, values in labels.items() for value in values}
    counts.update(dict.fromkeys((*flags, "seer_turns", "trace_unverified"), 0))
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
        for key in labels:
            counts[f"{key}_{trace[key]}"] += 1
        for key in flags:
            counts[key] += trace[key]
    return counts
