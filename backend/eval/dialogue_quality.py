"""Auditable, role-safe scoring for one public challenge or reply."""

from __future__ import annotations

import re
from typing import Any
from unicodedata import normalize

from backend.domains.werewolf.ballots import ballot_days
from backend.domains.werewolf.ballots import ballot_evidence
from backend.domains.werewolf.ballots import player_aliases
from backend.domains.werewolf.discussion import QUESTION
from backend.domains.werewolf.discussion import addressed_to
from backend.domains.werewolf.discussion import directly_addressed
from backend.domains.werewolf.discussion import open_question_seq

DIALOGUE_RUBRIC = "challenge-reply-v4"
LEGACY_RUBRIC = "challenge-reply-v2"
_ANCHOR = re.compile(r"你刚才|你说|刚才那句|上一轮|昨天|这张票|那张票|这条发言|这条记录|你投")
_ANSWER = re.compile(r"因为|所以|我说的是|你问|关于|这点|这个问题|我承认|我收回|我改口|我坚持|我刚才看错")
_UPDATE = re.compile(r"我承认|我收回|我改口|我修正|我改了|我坚持|我仍然|我刚才看错|这点我")
_CJK = re.compile(r"[\u3400-\u9fff]+")


def _cjk_bigrams(text: str) -> set[str]:
    terms = set()
    for run in _CJK.findall(normalize("NFKC", text)):
        terms.update(run[index : index + 2] for index in range(max(0, len(run) - 1)))
    return terms


def _targeted(text: str, player: dict[str, Any]) -> bool:
    name = normalize("NFKC", str(player.get("name") or ""))
    seat = str(player.get("seat") or "")
    return addressed_to(text, int(seat) if seat.isdecimal() else 0, name if len(name) >= 2 else "")


def _history(observation: dict[str, Any], day: int) -> list[dict[str, Any]]:
    return [
        event
        for event in observation.get("public_events") or []
        if event.get("type") == "CHAT_MESSAGE"
        and event.get("visibility", "public") == "public"
        and int(event.get("day") or 0) == day
        and isinstance((event.get("payload") or {}).get("speech"), str)
    ]


def _shares_phrase(text: str, source: str) -> bool:
    # 比对连续原话，保留座号，避免将“对3号的信任”误归给“对4号的信任”。
    text = normalize("NFKC", text)
    for phrase in re.findall(r"[\u3400-\u9fff0-9]{5,}", normalize("NFKC", source)):
        for pos in range(len(phrase) - 4):
            part = phrase[pos : pos + 5]
            if part[0].isdigit() and (pos and phrase[pos - 1].isdigit() or not re.search(r"(?<!\d)" + part, text)):
                continue
            if part in text and re.search(r"票|投|信任|支持|改口|站边|怀疑|放逐|查验|查杀|金水|警徽|保人", part):
                return True
    return False


_BADGE = re.compile(r"警长选举|警徽|竞选|警选")
_ROUND = rf"(?:{_BADGE.pattern}|放逐(?:首轮|加赛)?|加赛|首轮|PK)"
_DATE = r"(?:昨天|今天|第[0-9一二三四五六七八九十]{1,3}天)"
_SEAT = r"[0-9一二三四五六七八九十]+号"
_TARGET = rf"(?:投|选|支持|给|送走)(?:的|了|给了?|的是)?(?:谁|几号|哪一?位|{_SEAT}(?:还是{_SEAT})?)"
# A personal target request has a named recipient and a bounded ballot predicate.
# Reports, hypotheticals and future plans must not inherit a matching past vote.
_TARGET_REQUEST = re.compile(
    rf"(?:{_SEAT}[, :]?)?{_DATE}?(?:平票后)?(?:(?:那张)?{_ROUND}[时票]?)?你"
    r"(?:说你?(?:昨晚|昨天|今天|之前)?(?:想|考虑|权衡|决定)(?:过|好|清楚)?了?,那)?"
    rf"(?:的|在)?{_DATE}?"
    rf"(?:是不是|是否)?(?:在|把)?(?:{_ROUND}(?:时|票)?(?:和{_ROUND})?)?(?:分别|各|都|究竟|是不是|还是|坚持|明明|是){{0,2}}"
    rf"(?:{_TARGET}了?(?:,{_ROUND}(?:环节)?又?想?{_TARGET}|,(?:怎么|为何|为什么)(?:还)?说没投[他她])?"
    rf"|给{_SEAT}投过{_ROUND}票)",
    re.I,
)


def _requested_votes(question: str, votes: list[dict], actor: str, day: int) -> list[str]:
    """Select the requested rounds independently of any answer. Ambiguity never supplies a target."""
    days = ballot_days(question, day)
    badge = bool(_BADGE.search(question))
    runoff = bool(re.search("加赛|PK", question, re.I))
    exile = "放逐" in question or "首轮" in question or runoff
    if len(days) > 1:
        return []
    groups = []
    if badge:
        groups.append({"DAY_BADGE_ELECTION"})
    if exile:
        groups.append({"DAY_VOTE"})
    if not groups:
        groups.append({"DAY_BADGE_ELECTION", "DAY_VOTE"})
    if len(groups) == 2 and not (len(re.findall(_TARGET, question)) == 2 or re.search(r"分别|各|都", question)):
        return []
    refs = []
    for phases in groups:
        matches = [
            v
            for v in votes
            if v.get("phase") in phases
            and 0 < (v.get("day") or 0) <= day
            and (not days or v["day"] in days)
            and (
                v["phase"] != "DAY_VOTE"
                or not (runoff or "首轮" in question)
                or bool((v.get("payload") or {}).get("is_pk_vote")) == runoff
            )
        ]
        # Resolve the round before inspecting the actor. An absent ballot in a
        # different round neither proves abstention nor disambiguates a question.
        if len({(v["day"], v["phase"], bool((v.get("payload") or {}).get("is_pk_vote"))) for v in matches}) != 1:
            return []
        matches = [v for v in matches if (v.get("payload") or {}).get("voter_id") == actor]
        if len(matches) != 1 or not matches[0].get("id") or sum(v.get("id") == matches[0]["id"] for v in votes) != 1:
            return []
        refs.append(matches[0])
    if len({v["day"] for v in refs}) > 1:
        return []
    return [v["id"] for v in refs]


def _verified_votes(observation: dict, actor: str, players: list[dict], text: str, incoming: dict) -> list[str] | None:
    """None means a direct request for targets was not fully answered. Topic overlap cannot replace a ballot."""
    seq = incoming.get("seq") or 0
    votes = [
        e
        for e in observation.get("public_events") or []
        if e.get("type") == "VOTE_CAST" and e.get("visibility") == "public" and 0 < (e.get("seq") or 0) < seq
    ]
    aliases = player_aliases(players)
    question = normalize("NFKC", incoming["payload"]["speech"])
    question = re.sub(r",你(?:有|能|怎么想|怎么看)[^,。]*[吗?]+$", "", question).rstrip("?吗")
    personal = "你" in question and {p["id"] for p in players if p.get("id") and _direct_target(question, p)} == {actor}
    asks_target = (
        personal
        and bool(re.search(r"投|票|放逐|警徽|警选|选举|竞选|加赛|首轮|PK", question, re.I))
        and bool(_TARGET_REQUEST.fullmatch(question))
    )
    supported, conflicts, unverified = ballot_evidence(text, actor, aliases, votes, incoming["day"])
    if asks_target:
        refs = _requested_votes(question, votes, actor, incoming["day"])
        if not refs or conflicts or unverified:
            return None
        explicit, _, _ = ballot_evidence(text, actor, aliases, votes, incoming["day"], targets_only=True)
        return refs if set(refs).issubset(explicit) else None
    if not supported or conflicts or unverified:
        return []
    # 只有明确向本人发问才解析第二人称。只在问句里还原投票前提，
    # 保留日期、轮次、条件词和转述标记，不能据此推断提问者实际投过这张票。
    if personal:
        aliases["你"] = actor
        question = re.sub(r"(你(?:昨天|今天|上轮)?)(?:为什么|为何|怎么)(?=(?:没有|没)?投)", r"\1", question)
        question = re.sub(r"((?:没|没有)投)(?!给|了|向|票)", r"\1给", question)
    speaker = incoming["payload"].get("actor_id") or ""
    cited, disputed, _ = ballot_evidence(question, speaker, aliases, votes, incoming["day"])
    return [ref for ref in supported if ref in cited or ref in disputed]


def _reply_kind(question: str, text: str) -> str:
    """Recognize a stated plan or an objection, without treating either as proof."""
    question, text = normalize("NFKC", question), normalize("NFKC", text)
    if re.search(r"分歧|意见不合|争论|如何处理|先倾听|先表态|先听谁", question):
        if re.search(
            r"(?:我(?:会|选|建议|打算|准备)|应该|不妨).{0,10}先.{0,10}(?:倾听|听|表态|报|说|明确|核对|解释)", text
        ) and re.search(r"再|然后|理由|这样|避免|免得|依据|以便|因为|才能", text):
            return "plan"
    if re.search(r"你.{0,10}(?:说|提到|认为|根据|基于|支持|查验|占卜)", question):
        targets = set(re.findall(r"(?:\d+|[一二三四五六七八九十]+)号", text))
        if targets and not targets.issubset(set(re.findall(r"(?:\d+|[一二三四五六七八九十]+)号", question))):
            return ""
        if re.search(r"我没(?:有)?说过|找不到.{0,8}原话|不能证明|不能说明|无法证实|这个前提我不认", text) and (
            len(_cjk_bigrams(text) & _cjk_bigrams(question)) >= 2
            or re.search(r"查验|占卜", question)
            and re.search(r"查验|占卜", text)
        ):
            return "disputed_premise"
    return ""


def score_public_dialogue(decision: dict[str, Any], *, legacy: bool = False) -> dict[str, Any] | None:
    rubric = LEGACY_RUBRIC if legacy else DIALOGUE_RUBRIC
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
    by_seq = {int(e.get("seq") or 0): e for e in history}
    seq = decision.get("reply_to_seq") or open_question_seq(
        [(n, str(e["payload"].get("actor_id") or ""), e["payload"]["speech"]) for n, e in by_seq.items()],
        actor,
        int(self_player["seat"]) if str(self_player.get("seat")).isdecimal() else 0,
        normalize("NFKC", str(self_player.get("name") or "")),
        direct_only=not legacy,
    )
    incoming = by_seq.get(seq)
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
        verified = []
        kind = ""
        if not legacy:
            kind = _reply_kind(prior_text, text)
            verified = _verified_votes(observation, actor, players, text, incoming)
            answer = bool(
                verified is not None
                and (answer and prior_terms & reply_terms or verified or kind)
                and text.strip() != prior_text.strip()
                and not text.rstrip().endswith(("？", "?"))
            )
            verified = verified or []
            update = update and answer
        # Explicitly addressing the question and reusing its topic are separate
        # observable signals. A position update is recorded without requiring
        # concession, since a reasoned defense can also be a good reply.
        relevance = round(0.5 * float(answer) + 0.3 * float(addressed) + 0.2 * min(1.0, topic_overlap * 2), 3)
        score = round(0.5 * relevance + 0.3 * float(answer) + 0.2 * float(update), 3)
        return {
            "rubric": rubric,
            "mode": "reply",
            "score": score,
            "relevance": round(relevance, 3),
            "topic_overlap": topic_overlap,
            "direct_answer": answer,
            **({} if legacy else {"verified_ballot_ids": verified, "reply_kind": kind or None}),
            "position_update": update,
            "evidence_event_ids": [str(incoming.get("id"))] if incoming.get("id") else [],
        }

    targets = [p for p in players if str(p.get("id") or "") != actor and _targeted(text, p)]
    if not targets or not QUESTION.search(text):
        return None
    related = [
        event
        for event in history
        if str((event.get("payload") or {}).get("actor_id") or "") in {str(p.get("id") or "") for p in targets}
        and len(_cjk_bigrams(text) & _cjk_bigrams(str((event.get("payload") or {}).get("speech") or ""))) >= 2
    ]
    if not legacy:
        called = {p["id"] for p in targets if p.get("id") and _direct_target(text, p)}
        related = [e for e in related if e["payload"].get("actor_id") in called]
        if not _ANCHOR.search(text):
            related = [e for e in related if _shares_phrase(text, e["payload"]["speech"])]
    anchored = bool(related) and (not legacy or bool(_ANCHOR.search(text)))
    asks_answerable = bool(re.search(r"哪|什么|为什么|怎么|是否|吗|？|\?", text))
    target_precision = round(1 / len(targets), 3)
    score = round(0.35 + 0.25 * anchored + 0.2 * asks_answerable + 0.2 * target_precision, 3)
    return {
        "rubric": rubric,
        "mode": "challenge",
        "score": score,
        "specific_anchor": anchored,
        "answerable_question": asks_answerable,
        "target_count": len(targets),
        "target_precision": target_precision,
        "evidence_event_ids": [str(related[-1].get("id"))] if anchored and related and related[-1].get("id") else [],
    }


def _direct_target(text: str, player: dict) -> bool:
    seat = str(player.get("seat") or "")
    name = normalize("NFKC", str(player.get("name") or ""))
    return directly_addressed(text, int(seat) if seat.isdecimal() else 0, name)


def dialogue_learning_block(decision: dict[str, Any], metric: dict[str, Any]) -> str:
    """Screen examples separately so the historical v2 score remains comparable."""
    evidence = metric.get("evidence_event_ids") or []
    observation = decision.get("observation") or {}
    actor = decision.get("player_id")
    players = [*(observation.get("players") or []), observation.get("self_player") or {}]
    history = _history(observation, int(decision.get("day") or 0))
    incoming = next((e for e in history if e.get("id") and str(e["id"]) in evidence), None)
    text = str(decision.get("raw_text") or "")
    if metric.get("mode") == "challenge":
        if not incoming or not metric.get("specific_anchor"):
            return "unanchored_challenge"
        targets = {p["id"] for p in players if p.get("id") and p["id"] != actor and _direct_target(text, p)}
        if not metric.get("answerable_question") or targets != {incoming["payload"].get("actor_id")}:
            return "ambiguous_challenge"
        return ""
    if metric.get("mode") != "reply":
        return "unknown_dialogue"
    player = next((p for p in players if p.get("id") == actor), {})
    if not incoming:
        return "missing_question"
    question = incoming["payload"]["speech"]
    if not _direct_target(question, player):
        return "indirect_mention"
    if text.strip() == question.strip():
        return "echoed_question"
    if metric.get("reply_kind") and not metric.get("verified_ballot_ids"):
        return "unsubstantiated_reply"
    shared_topic = len(_cjk_bigrams(question) & _cjk_bigrams(text)) >= 2
    if not metric.get("direct_answer") or not (shared_topic or metric.get("verified_ballot_ids")):
        return "unsubstantiated_reply"
    return ""
