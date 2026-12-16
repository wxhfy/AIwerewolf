"""Compact public references for one speaking turn, independent of role or suspicion."""

from __future__ import annotations

import re
from typing import Any
from unicodedata import normalize

from backend.agent_harness.contracts import DecisionRequest

SPEAKING_TURNS = {
    "werewolf.badge_speech": "竞选警长。说清你会怎样处理一个具体的分歧，或向另一位候选人追问。",
    "werewolf.talk": "轮到你发言。有人质疑你就回应争议，否则找一个具体的分歧追问或反驳。",
    "werewolf.pk_speech": "你正处在放逐平票加赛。回应导致你上票的关键指控，争取还在犹豫的人。",
    "werewolf.sheriff_closing": "警长归票。给出你今天最想投的在场者和决定性理由，回应最强的反对意见。",
    "werewolf.last_words": "这是遗言。留下一条其他人能核实的线索或分歧，不再承诺自己下一轮的行动。",
}


_SEAT_LABELS = "一 二 三 四 五 六 七 八 九 十 十一 十二".split()


def addressed_to(text: str, seat: int, name: str) -> bool:
    text = normalize("NFKC", text)
    if name and name in text:
        return True
    if seat <= 0:
        return False
    label = f"{seat}|{_SEAT_LABELS[seat - 1]}" if 1 <= seat <= len(_SEAT_LABELS) else str(seat)
    return bool(re.search(rf"(?<![\d一二三四五六七八九十])(?:{label})\s*[号號座]", text))


def public_discussion(request: DecisionRequest) -> dict[str, Any]:
    """Join the visible window with bounded public phase summaries, never private beliefs."""
    info = request.information_state
    actor = request.actor.actor_id
    day = info.observation.get("day") or request.domain_metadata.get("day")
    players = [*(info.observation.get("players") or []), info.observation.get("self_player") or {}]
    seats = {p["id"]: int(p["seat"]) for p in players if p.get("id") and p.get("seat")}
    names = {p["id"]: normalize("NFKC", p["name"]) for p in players if p.get("id") and p.get("name")}
    name = names.get(actor, "")
    if len(name) < 2 or any(pid != actor and name in other for pid, other in names.items()):
        name = ""
    speeches, ballots = {}, {}

    def add(kind, seq, when, phase, payload):
        if not seq or not when or (day and when > day):
            return
        if kind == "CHAT_MESSAGE":
            pid = payload.get("actor_id") or payload.get("speaker_id")
            text = payload.get("speech") or payload.get("text") or payload.get("message")
            if pid in seats and text:
                speeches[seq] = (
                    pid,
                    {"seq": seq, "day": when, "speaker": f"{seats[pid]}号", "text": str(text).strip()[:120]},
                )
            return
        if kind != "VOTE_CAST" or phase not in {"DAY_BADGE_ELECTION", "DAY_VOTE"}:
            return
        voter, target = payload.get("voter_id"), payload.get("target_id")
        if voter not in seats or target not in seats:
            return
        election = phase == "DAY_BADGE_ELECTION"
        weight = payload.get("vote_weight", 1)
        if type(weight) not in (int, float) or weight not in (1, 1.5) or (election and weight != 1):
            return
        label = "警长选举" if election else "放逐加赛" if payload.get("is_pk_vote") else "放逐"
        ballots[seq] = (
            voter,
            target,
            {
                "seq": seq,
                "day": when,
                "round": label,
                "fact": f"{seats[voter]}号投给了{seats[target]}号",
                "weight": weight,
            },
        )

    memory = (info.private_memory or ({},))[0]
    for summary in memory.get("public_phase_summaries") or []:
        for key, kind in (("speeches", "CHAT_MESSAGE"), ("votes", "VOTE_CAST")):
            for item in summary.get(key) or []:
                add(kind, item.get("seq"), summary.get("day"), summary.get("phase"), item)
    for event in info.visible_history:
        if event.get("visibility") == "public":
            add(event.get("type"), event.get("seq"), event.get("day"), event.get("phase"), event.get("payload") or {})

    # Keep the latest other voice, plus a current challenge since our own last turn.
    # A newer statement by the same speaker may already have retracted an earlier one.
    latest_by_speaker = {}
    for seq in sorted(speeches, reverse=True):
        pid, speech = speeches[seq]
        latest_by_speaker.setdefault(pid, speech)
    prior = latest_by_speaker.pop(actor, {})
    last_turn = prior.get("seq", 0)
    reply = {}
    chosen = list(latest_by_speaker.items())[:1]
    if actor in seats:
        for pid, speech in latest_by_speaker.items():
            if speech["seq"] <= last_turn:
                break
            if addressed_to(speech["text"], seats[actor], name):
                if prior:
                    reply["prior_reply"] = prior
                if pid != chosen[0][0]:
                    chosen.append((pid, speech))
                break
    references = []
    if ballots:
        latest = ballots[max(ballots)][2]
        same_round = [v for v in ballots.values() if (v[2]["day"], v[2]["round"]) == (latest["day"], latest["round"])]
        # Prefer votes linked to the conversation, then our own statement of record.
        speakers = {s[0] for s in chosen}
        same_round.sort(
            key=lambda v: (v[0] in speakers, v[0] == actor, v[1] == actor, v[1] in speakers, v[2]["seq"]), reverse=True
        )
        references = [v[2] for v in same_round[:3]]
    return {"speeches": [s[1] for s in reversed(chosen)], "ballots": references, **reply}
