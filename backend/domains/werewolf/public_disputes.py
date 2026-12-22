"""Collect public evidence before the recent-event window moves past the original speech."""

from __future__ import annotations

import re
from collections import defaultdict

from backend.agent_harness.contracts import DecisionRequest
from backend.domains.werewolf.pledges import vote_pledge
from backend.domains.werewolf.seer import disavowed_declaration

# Deliberately narrow. Quoting a claimant, or saying “我是预言家的金水”, is not a role claim.
_ROLE = re.compile(r"^我(?:是|跳)(预言家|女巫|猎人|守卫|白痴|村民|平民)(?=[，,。！!；;]|$)")


def public_disputes(request: DecisionRequest, reports: list[dict]) -> dict:
    """One strongest lead per other living speaker. No text or unannounced ballots in the result."""
    obs = request.information_state.observation
    if request.domain_metadata.get("alignment") != "village" or obs.get("phase") not in {
        "DAY_SPEECH",
        "DAY_SHERIFF_CLOSING",
        "DAY_VOTE",
    }:
        return {}
    day = obs.get("day")
    players = obs.get("players") or []
    if not day or not all(p.get("id") and type(p.get("seat")) is int for p in players):
        return {}
    roster = {p["id"]: p["seat"] for p in players}
    active = {p["id"] for p in players if p.get("alive")} - {request.actor.actor_id}
    roles = defaultdict(dict)
    checks = defaultdict(list)
    offered = {}
    leads = {}

    def record(speaker, seq, strength, reason):
        if (strength, seq) > leads.get(speaker, (0, 0))[:2]:
            leads[speaker] = (strength, seq, reason)

    for event in sorted(request.information_state.visible_history, key=lambda e: e.get("seq") or 0):
        seq, date = event.get("seq"), event.get("day")
        if event.get("visibility") != "public" or not seq or not date or date > day:
            continue
        data = event.get("payload") or {}
        if event.get("type") == "CHAT_MESSAGE":
            actor = data.get("actor_id")
            if actor not in active or event.get("phase") not in {
                "DAY_SPEECH",
                "DAY_SHERIFF_CLOSING",
                "DAY_BADGE_SPEECH",
            }:
                continue
            text = (data.get("speech") or "").strip()
            if (match := _ROLE.match(text)) and not disavowed_declaration(text):
                name = "村民" if match[1] == "平民" else match[1]
                previous = next(iter(roles[actor]), None)
                roles[actor][name] = seq
                if previous and name != previous:
                    record(actor, seq, 2, f"先后自称{previous}和{name}，身份说法不同")
            if date < day and event["phase"] != "DAY_BADGE_SPEECH":
                key = date, actor
                offered[key] = vote_pledge(text, previous=offered.get(key))
        elif event.get("type") == "VOTE_CAST" and event.get("phase") == "DAY_VOTE" and date < day:
            if data.get("is_pk_vote") or data.get("badge_election"):
                continue
            actor = data.get("voter_id")
            pledge = offered.pop((date, actor), None)
            target = roster.get(data.get("target_id"))
            if pledge in roster.values() and target and pledge != target and roster[actor] not in (pledge, target):
                record(actor, seq, 1, f"第{date}天报票给{pledge}号，放逐首轮却投了{target}号")

    for item in reports:
        speaker = item["speaker_id"]
        if speaker not in active:
            continue
        if item.get("prior_reveal") == "report_refuted":
            record(speaker, item["reveal_seq"], 4, "先前报验与公开翻牌冲突")
        if item["conflict"]:
            record(speaker, item["seq"], 3, "对同一席位报过矛盾的查验结果")
        if item.get("first_day") and item["first_day"] <= day:
            checks[speaker].append((item["first_day"], item["first_seq"]))
    for speaker, claims in checks.items():
        # Reports already collapse repeats of the same target. Test every prefix:
        # waiting until day two cannot make two separate first-night checks possible.
        for count, (date, seq) in enumerate(sorted(claims), 1):
            if count > date:
                record(speaker, seq, 3, f"第{date}天已报过{count}个不同目标，超过可查验夜数")
                break
    return {
        "seer_claimants": [pid for pid in roles if "预言家" in roles[pid]],
        "leads": [
            {"speaker_id": pid, "seq": seq, "reason": reason, "check_conflict": strength >= 3}
            for pid, (strength, seq, reason) in sorted(leads.items(), key=lambda item: item[1][:2], reverse=True)
        ],
    }
