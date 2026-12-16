"""Auditable, role-safe scoring for one public challenge or reply."""

from __future__ import annotations

import re
from typing import Any
from unicodedata import normalize

_QUESTION = re.compile(r"[？?]|吗|为什么|怎么|凭什么|能否|是不是|是否|哪一点|哪张票")
_ANCHOR = re.compile(r"你刚才|你说|刚才那句|上一轮|昨天|这张票|那张票|这条发言|这条记录|你投")
_ANSWER = re.compile(r"因为|所以|我说的是|你问|关于|这点|这个问题|我承认|我收回|我改口|我坚持|我刚才看错")
_UPDATE = re.compile(r"我承认|我收回|我改口|我修正|我改了|我坚持|我仍然|我刚才看错|这点我")
_SEATS = "一二三四五六七八九十"
_CJK = re.compile(r"[\u3400-\u9fff]+")


def _cjk_bigrams(text: str) -> set[str]:
    terms = set()
    for run in _CJK.findall(normalize("NFKC", text)):
        terms.update(run[index : index + 2] for index in range(max(0, len(run) - 1)))
    return terms


def _targeted(text: str, player: dict[str, Any]) -> bool:
    text = normalize("NFKC", text)
    name = normalize("NFKC", str(player.get("name") or ""))
    seat = str(player.get("seat") or "")
    seat_labels = {str(index): _SEATS[index - 1] for index in range(1, 11)}
    label = seat_labels.get(seat, "")
    return bool(
        (len(name) >= 2 and name in text)
        or (seat and re.search(rf"(?<!\d){re.escape(seat)}\s*[号號座]", text))
        or (label and re.search(rf"{label}\s*[号號座]", text))
    )


def _history(observation: dict[str, Any], day: int) -> list[dict[str, Any]]:
    return [
        event
        for event in observation.get("public_events") or []
        if event.get("type") == "CHAT_MESSAGE"
        and event.get("visibility", "public") == "public"
        and int(event.get("day") or 0) == day
        and isinstance((event.get("payload") or {}).get("speech"), str)
    ]


def score_public_dialogue(decision: dict[str, Any]) -> dict[str, Any] | None:
    text = str(decision.get("raw_text") or "").strip()
    if decision.get("phase") not in {"DAY_SPEECH", "DAY_BADGE_SPEECH", "DAY_PK_SPEECH", "DAY_SHERIFF_CLOSING"}:
        return None
    observation = decision.get("observation") or {}
    actor = str(decision.get("player_id") or "")
    if not text or not actor or observation.get("player_id") != actor:
        return None
    players = [*observation.get("players", []), observation.get("self_player") or {}]
    self_player = next((p for p in players if str(p.get("id") or "") == actor), None)
    if not self_player:
        return None
    history = _history(observation, int(decision.get("day") or 0))
    last_actor_seq = max(
        (
            int(event.get("seq") or 0)
            for event in history
            if str((event.get("payload") or {}).get("actor_id") or "") == actor
        ),
        default=0,
    )

    # A reply is measurable only when a visible, earlier message explicitly
    # addressed the current actor and was phrased as a challenge.
    incoming = next(
        (
            event
            for event in reversed(history)
            if str((event.get("payload") or {}).get("actor_id") or "") != actor
            and int(event.get("seq") or 0) > last_actor_seq
            and _targeted(str((event.get("payload") or {}).get("speech") or ""), self_player)
            and _QUESTION.search(str((event.get("payload") or {}).get("speech") or ""))
        ),
        None,
    )
    if incoming:
        prior_text = str((incoming.get("payload") or {}).get("speech") or "")
        answer = bool(_ANSWER.search(text))
        update = bool(_UPDATE.search(text))
        target = next(
            (
                p
                for p in players
                if str(p.get("id") or "") == str((incoming.get("payload") or {}).get("actor_id") or "")
            ),
            {},
        )
        addressed = _targeted(text, target)
        prior_terms, reply_terms = _cjk_bigrams(prior_text), _cjk_bigrams(text)
        topic_overlap = round(len(prior_terms & reply_terms) / len(prior_terms), 3) if prior_terms else 0.0
        # Explicitly addressing the question and reusing its topic are separate
        # observable signals. A position update is recorded without requiring
        # concession, since a reasoned defense can also be a good reply.
        relevance = round(0.5 * float(answer) + 0.3 * float(addressed) + 0.2 * min(1.0, topic_overlap * 2), 3)
        score = round(0.5 * relevance + 0.3 * float(answer) + 0.2 * float(update), 3)
        return {
            "rubric": "challenge-reply-v1",
            "mode": "reply",
            "score": score,
            "relevance": round(relevance, 3),
            "topic_overlap": topic_overlap,
            "direct_answer": answer,
            "position_update": update,
            "evidence_event_ids": [str(incoming.get("id"))] if incoming.get("id") else [],
        }

    targets = [p for p in players if str(p.get("id") or "") != actor and _targeted(text, p)]
    if not targets or not _QUESTION.search(text):
        return None
    related = [
        event
        for event in history
        if str((event.get("payload") or {}).get("actor_id") or "") in {str(p.get("id") or "") for p in targets}
        and len(_cjk_bigrams(text) & _cjk_bigrams(str((event.get("payload") or {}).get("speech") or ""))) >= 2
    ]
    anchored = bool(_ANCHOR.search(text)) and bool(related)
    asks_answerable = bool(re.search(r"哪|什么|为什么|怎么|是否|吗|？|\?", text))
    target_precision = round(1 / len(targets), 3)
    score = round(0.35 + 0.25 * anchored + 0.2 * asks_answerable + 0.2 * target_precision, 3)
    return {
        "rubric": "challenge-reply-v1",
        "mode": "challenge",
        "score": score,
        "specific_anchor": anchored,
        "answerable_question": asks_answerable,
        "target_count": len(targets),
        "target_precision": target_precision,
        "evidence_event_ids": [str(related[-1].get("id"))] if anchored and related and related[-1].get("id") else [],
    }
