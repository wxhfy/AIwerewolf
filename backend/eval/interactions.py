"""Finished-match evidence. Keep the private transcript and model reasoning out of the result."""

from __future__ import annotations

import re

from backend.domains.werewolf.decision_adapter import pack_proposals
from backend.eval.dialogue_quality import score_public_dialogue
from backend.eval.provenance import model_decision
from backend.eval.speech_signals import speech_signals


def _single_suspect(text, actor, roster, day):
    """Report only a single expressed target. A question or a past vote is not a stance."""
    statements = [
        part
        for part in re.findall(r"[^。!?！？；;\n]+[。!?！？；;]?", text)
        if not re.search(r"[?？“”「」]|如果|假如|假设|要是|昨天|昨日|上轮|上一次|投过|投了|收回|撤回|说|转述", part)
    ]
    if not statements:
        return None
    suspects = speech_signals("。".join(statements), actor, roster, [], day=day)["suspected_players"]
    return suspects[0] if len(suspects) == 1 else None


def interactions(players, events, decisions, records):
    seats = {p.id: p.seat for p in players}
    roster = [{"id": p.id, "seat": p.seat, "name": p.name} for p in players]
    by_id = {e["id"]: e for e in events if e.get("id")}
    ledger = {r.id: r for r in records}
    counts = {
        "model_actions": 0,
        "policy_changes": 0,
        "speech_rewrites": 0,
        "night_choices": 0,
        "proposals_seen": 0,
        "proposal_matches": 0,
        "replies": 0,
        "replies_with_vote": 0,
        "replies_with_stance": 0,
        "votes_matching_stance": 0,
        "reply_repairs": 0,
    }
    changes = []
    paths = []
    ballots = {}
    replies = {}
    for decision in decisions:
        row = ledger.get(decision["id"])
        actor = decision["player_id"]
        meta = decision.get("metadata") or {}
        day = decision["day"]
        if not row or row.player_id != actor or actor not in seats or getattr(row, "is_valid", True) is False:
            continue
        real = model_decision(getattr(row, "provider", None), meta)
        counts["model_actions"] += int(real)
        if real:
            counts["policy_changes"] += int(bool(meta.get("policy_overridden")))
            counts["speech_rewrites"] += int(
                bool(meta.get("speech_rewritten") or meta.get("speech_repetition_repaired"))
            )
            counts["reply_repairs"] += int(bool(meta.get("speech_reply_repaired")))
        refs = decision.get("evidence_event_ids") or []
        if not refs or any(ref not in by_id for ref in refs) or decision.get("view_error"):
            continue
        group = [by_id[ref] for ref in refs]
        event = group[0]
        data = event.get("payload") or {}
        phase = decision["phase"]
        target = decision.get("target_id")
        if any(e["day"] != day or e.get("phase") != phase for e in group):
            continue
        options = {o.get("option_id"): o.get("target_id") for o in meta.get("candidate_actions") or []}
        if (
            phase == "NIGHT_WOLF_ACTION"
            and real
            and data.get("kind") == "wolf_attack_vote"
            and data.get("actor_id") == actor
            and target
            and target == data.get("target_id")
        ):
            view = decision.get("observation") or {}
            # Reuse only private events actually delivered before this decision.
            private = [
                e
                for e in view.get("private_events", [])
                if e.get("id") in by_id
                and by_id[e["id"]].get("visibility") == "private"
                and actor in by_id[e["id"]].get("visible_to", [])
                and by_id[e["id"]]["seq"] < event["seq"]
            ]
            proposals = pack_proposals(
                actor,
                day,
                phase,
                view.get("known_wolves") or [],
                view.get("players") or [],
                [by_id[e["id"]] for e in private],
                set(options.values()),
            )
            counts["night_choices"] += 1
            counts["proposals_seen"] += bool(proposals)
            counts["proposal_matches"] += any(p["target_seat"] == seats.get(target) for p in proposals)
        if any(e.get("visibility") != "public" for e in group):
            continue
        if (
            phase == "DAY_VOTE"
            and event["type"] == "VOTE_CAST"
            and data.get("voter_id") == actor
            and target in seats
            and target == data.get("target_id")
            and not data.get("badge_election")
        ):
            ballots.setdefault((actor, day), []).append((event["seq"], target, bool(data.get("is_pk_vote"))))
            original = options.get(meta.get("policy_original_option_id"))
            if (
                real
                and meta.get("policy_overridden")
                and original in seats
                and original != target
                and target in options.values()
            ):
                changes.append(
                    {
                        "day": day,
                        "seat": seats[actor],
                        "original": seats[original],
                        "executed": seats[target],
                        "pk": bool(data.get("is_pk_vote")),
                    }
                )
        if phase != "DAY_SPEECH" or event["type"] != "CHAT_MESSAGE" or data.get("actor_id") != actor:
            continue
        metric = score_public_dialogue(decision)
        if not metric or metric["mode"] != "reply" or not metric.get("evidence_event_ids"):
            continue
        question = by_id.get(metric["evidence_event_ids"][0])
        if (
            not question
            or question.get("visibility") != "public"
            or question["seq"] >= event["seq"]
            or question["day"] != day
        ):
            continue
        counts["replies"] += 1
        key = (actor, day)
        if key not in replies or replies[key][0] < event["seq"]:
            asker = question["payload"].get("actor_id")
            if asker not in seats or asker == actor:
                continue
            # Use only an earlier public turn present in this speaker's original view.
            seen = {e.get("id") for e in (decision.get("observation") or {}).get("public_events", [])}
            earlier = max(
                (
                    e
                    for e in events
                    if e.get("id") in seen
                    and e["day"] == day
                    and e["seq"] < question["seq"]
                    and e["type"] == "CHAT_MESSAGE"
                    and e.get("phase") == phase
                    and e.get("visibility") == "public"
                    and e["payload"].get("actor_id") == actor
                ),
                key=lambda e: e["seq"],
                default=None,
            )
            before = _single_suspect(earlier["payload"].get("speech", ""), actor, roster, day) if earlier else None
            after = _single_suspect(decision["raw_text"], actor, roster, day)
            replies[key] = (event["seq"], asker, before, after)
    for key, (seq, asker, before, after) in replies.items():
        next_vote = min((vote for vote in ballots.get(key, []) if vote[0] > seq), default=None)
        if next_vote:
            actor, day = key
            _, target, pk = next_vote
            counts["replies_with_vote"] += 1
            if after is not None:
                counts["replies_with_stance"] += 1
                counts["votes_matching_stance"] += target == after
            paths.append(
                {
                    "day": day,
                    "speaker": seats[actor],
                    "asker": seats[asker],
                    "before": seats.get(before),
                    "after": seats.get(after),
                    "executed": seats[target],
                    "pk": pk,
                }
            )
    return {**counts, "vote_changes": changes, "reply_ballots": paths}
