"""Conservative, public speech signals shared by replay and per-step scoring."""

from __future__ import annotations

import re
from unicodedata import normalize

from backend.domains.werewolf.ballots import VOTE_FACT
from backend.domains.werewolf.ballots import ballot_evidence
from backend.domains.werewolf.ballots import player_aliases

_ROLES = {
    "预言家": "Seer",
    "女巫": "Witch",
    "猎人": "Hunter",
    "守卫": "Guard",
    "村民": "Villager",
    "平民": "Villager",
    "狼人": "Werewolf",
    "白痴": "Idiot",
}
_CLAIM = re.compile(
    r"(?:^|[\s,。!、;])(?:我(?:就是|是|跳|身份是)(?:一张|个)?|i am |i'm )\s*("
    + "|".join([*_ROLES, *_ROLES.values()])
    + ")",
    re.I,
)
_ACCUSE = re.compile(r"(?:怀疑|踩|归票|投(?:票)?(?:给|向)?|放逐|出|vote(?: for)?)\s*$", re.I)
_DEFEND = re.compile(r"(?:保|站边|支持|相信|信|trust)\s*$", re.I)
_AS_WOLF = re.compile(r"^(?:像狼|是狼|是?铁狼|狼面大|有问题|(?:有点|很|比较)?可疑|偏狼|是?查杀|is a wolf)", re.I)
_AS_GOOD = re.compile(r"^(?:是?(?:铁好人|好人|金水)|不像狼|不是狼|偏好人?|像好人|is good)", re.I)


def private_admission(text: str) -> bool:
    """Flag first-person admissions without penalizing discussion of a possible wolf team."""
    return bool(
        re.search(
            r"private_reason|我们(?:的)?狼队|我们昨晚(?:决定|一起)?刀了"
            r"|(?:^|[，,。！？!?])我们狼(?:人)?(?:…|[.]{2}|昨晚|昨夜|决定|商量)"
            r"|(?:^|[，,。！？!?])(?:昨晚|昨夜|夜里)?我(?:们)?(?:昨晚|昨夜|夜里)?"
            r"(?:跟了[0-9一二三四五六七八九十]{1,3}号的刀|(?:和[0-9一二三四五六七八九十]{1,3}号)?"
            r"(?:提议|商量好|决定|同意)刀了?[0-9一二三四五六七八九十]{1,3}号)",
            text,
            re.I,
        )
    )


def speech_signals(text: str, actor: str, players: list[dict], public_votes: list[dict], *, day: int) -> dict:
    aliases = player_aliases(players)
    # Match the longest label first and never read an unknown 12号 as 2号.
    pattern = re.compile(
        r"(?<![0-9一二三四五六七八九十])(?:" + "|".join(map(re.escape, sorted(aliases, key=len, reverse=True))) + ")"
    )
    text = normalize("NFKC", text)
    claim = _CLAIM.search(text)
    role = _ROLES.get(claim[1], claim[1].title()) if claim else None
    mentioned, suspected, defended = [], [], []
    grounded, contradicted, unverified = ballot_evidence(text, actor, aliases, public_votes, day)
    for sentence in re.findall(r"[^。!?;\n]+[。!?;]?", text):
        previous = None
        clause = sentence
        for match in pattern.finditer(clause) if aliases else []:
            pid = aliases[match[0]]
            if not pid:
                continue
            prefix = clause[: match.start()].rstrip()
            suffix = clause[match.end() :].lstrip()
            # Distinguish a quoted ballot ("A voted for B") from the speaker's intent.
            reported = False
            if previous:
                between = clause[previous : match.start()].strip()
                ballot = VOTE_FACT.fullmatch(between)
                reported = bool(ballot or _ACCUSE.fullmatch(between) or _DEFEND.fullmatch(between))
            previous = match.end()
            if pid == actor:
                continue
            mentioned.append(pid)
            if reported or re.search(
                r"(?:不|没|别|勿|无需|不能|不要|并非|不是|没必要|不要再|don't|not)\s*.{0,3}$", prefix, re.I
            ):
                continue
            if re.search(r"(?:如果|假如|说|认为|觉得)$", prefix) and not prefix.endswith(("我认为", "我觉得")):
                continue
            if _AS_GOOD.search(suffix) or _DEFEND.search(prefix):
                defended.append(pid)
            elif _AS_WOLF.search(suffix) or _ACCUSE.search(prefix):
                suspected.append(pid)

    conflicts = set(suspected) & set(defended)
    suspected = [pid for pid in dict.fromkeys(suspected) if pid not in conflicts]
    defended = [pid for pid in dict.fromkeys(defended) if pid not in conflicts]
    flags = []
    # Public discussion of teammates and emphatic language are not violations.
    if private_admission(text):
        flags.append("private_info_leak_risk")
    if contradicted:
        flags.append("vote_record_conflict")
    if len(suspected) > 2:
        flags.append("accuses_many")
    if len(text) < 20:
        flags.append("short_speech")
    claims = ["role_claim"] if role else []
    if re.search(r"查杀|金水", text):
        claims.append("check_result")
    return {
        "claimed_role": role,
        "unverified_ballot_claim": unverified,
        "claims": claims,
        "risk_flags": flags,
        "stance": "claim" if role else "accuse" if suspected else "defend" if defended else "neutral",
        "suspected_players": suspected,
        "defended_players": defended,
        "mentioned_players": list(dict.fromkeys(mentioned)),
        "conflicting_event_ids": list(dict.fromkeys(contradicted))[-3:],
        "grounded_event_ids": list(dict.fromkeys(grounded))[-3:],
    }
