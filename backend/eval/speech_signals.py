"""Conservative, public speech signals shared by replay and per-step scoring."""

from __future__ import annotations

import re
from unicodedata import normalize

_SEATS = "一 二 三 四 五 六 七 八 九 十 十一 十二".split()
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
_VOTE_FACT = re.compile(r"(?:上轮|昨天|之前)?(?:投了|投给了?|选择了|票投给了?|投向了?|voted for)", re.I)


def _aliases(players: list[dict]) -> dict[str, str]:
    names = {}
    seats = {}
    for p in players:
        pid = p.get("id")
        if not pid:
            continue
        name = normalize("NFKC", p.get("name") or "")
        if name:
            # A duplicate display name cannot disambiguate two seats.
            names[name] = pid if names.get(name, pid) == pid else ""
        if p.get("seat"):
            seats[str(p["seat"])] = pid
    for seat, label in enumerate(_SEATS, 1):
        pid = seats.get(str(seat)) if players else f"{seat}号"
        if pid:
            names[f"{seat}号"] = names[f"{label}号"] = pid
    return names


def _check_vote(sentence: str, voter: str, target: str, day: int, ballots: list[dict]) -> tuple[str, str]:
    """Return a supporting or contradicting public event. Abstain when scope is ambiguous."""
    if re.search(r"\?|吗|是否|如果|假如|要是|可能|听说|据说|好像|不是|并非", sentence):
        return "", ""
    election = bool(re.search(r"警徽|竞选|选警长|上警|警长选举|选举警长", sentence))
    if "选择了" in sentence and not election and "投" not in sentence:
        return "", ""
    yesterday = "昨天" in sentence
    previous = "上轮" in sentence
    eligible = []
    for ballot in ballots:
        payload = ballot["payload"]
        if ballot.get("phase") not in ("DAY_BADGE_ELECTION", "DAY_VOTE"):
            continue
        if bool(payload.get("badge_election") or ballot.get("phase") == "DAY_BADGE_ELECTION") != election:
            continue
        if yesterday and (not day or ballot.get("day") != day - 1):
            continue
        eligible.append(ballot)
    if previous and eligible:
        # A new PK ballot supersedes the regular vote for "last round".
        last = eligible[-1]
        eligible = [
            b
            for b in eligible
            if b.get("day") == last.get("day")
            and bool(b["payload"].get("is_pk_vote")) == bool(last["payload"].get("is_pk_vote"))
        ]
    votes = [b for b in eligible if b["payload"].get("voter_id") == voter]
    for ballot in reversed(votes):
        if ballot["payload"].get("target_id") == target:
            return ballot["id"], ""
    if votes and (yesterday or previous):
        return "", votes[-1]["id"]
    return "", ""


def speech_signals(text: str, actor: str, players: list[dict], public_votes: list[dict], *, day: int) -> dict:
    aliases = _aliases(players)
    # Match the longest label first and never read an unknown 12号 as 2号.
    pattern = re.compile(
        r"(?<![0-9一二三四五六七八九十])(?:" + "|".join(map(re.escape, sorted(aliases, key=len, reverse=True))) + ")"
    )
    text = normalize("NFKC", text)
    claim = _CLAIM.search(text)
    role = _ROLES.get(claim[1], claim[1].title()) if claim else None
    mentioned, suspected, defended, grounded = [], [], [], []
    contradicted = []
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
                voter, end = previous
                between = clause[end : match.start()].strip()
                ballot = _VOTE_FACT.fullmatch(between)
                if ballot:
                    supporting, conflicting = _check_vote(sentence, voter, pid, day, public_votes)
                    if supporting:
                        grounded.append(supporting)
                    if conflicting:
                        contradicted.append(conflicting)
                reported = bool(ballot or _ACCUSE.fullmatch(between) or _DEFEND.fullmatch(between))
            previous = (pid, match.end())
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
    if re.search(r"private_reason|我们(?:的)?狼队|我们昨晚(?:决定|一起)?刀了", text, re.I):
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
        "claims": claims,
        "risk_flags": flags,
        "stance": "claim" if role else "accuse" if suspected else "defend" if defended else "neutral",
        "suspected_players": suspected,
        "defended_players": defended,
        "mentioned_players": list(dict.fromkeys(mentioned)),
        "conflicting_event_ids": list(dict.fromkeys(contradicted))[-3:],
        "grounded_event_ids": list(dict.fromkeys(grounded))[-3:],
    }
