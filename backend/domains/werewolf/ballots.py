"""Verify explicit statements against already visible public ballots, independent of roles."""

from __future__ import annotations

import re
from unicodedata import normalize

from backend.agent_harness.contracts import DecisionRequest

_SEATS = "一 二 三 四 五 六 七 八 九 十 十一 十二".split()


def player_aliases(players: list[dict]) -> dict[str, str]:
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


VOTE_FACT = re.compile(
    r"(?:上轮|昨天|今天|之前|第[0-9一二三四五六七八九十]{1,3}天)?(?:在?(?:警长选举|警徽竞选|放逐加赛|放逐首轮|放逐|加赛|PK)(?:中|时)?)?"
    r"(?:确实|的确)?(?:并?没(?:有)?|未曾)?(?:(?:把票|将票|的票|票)?(?:投了|投给了?|选择了|投向了?|voted for)|"
    r"(?:的票|票)(?:确实|的确)?给了|(?:第[0-9一二三四五六七八九十]{1,3}天)?的(?:放逐加赛|放逐|警徽|竞选|明)票"
    r"(?:确实|的确|是)?(?:给了|投给了?|投了|支持警长选举中的))",
    re.I,
)
# 只核实明确的本人参投陈述。没有本人的明票不能反推弃票。
_PARTICIPATION = re.compile(
    r"(?:^|[,:\s])我(?:昨天|今天|上轮|当时|之前)?(?:放逐加赛|放逐|警长选举|竞选)?(?:确实|的确)?"
    r"(?P<neg>没(?:有)?|未曾)?(?P<action>弃票|投了?(?:警徽|放逐|竞选)?票)了?(?=$|[,。!\s;])"
)
# “给某人投了票”和“没给某人投票”明确描述过去的票。单独“给某人投票”也可能是建议。
_GIVEN_VOTE = re.compile(r"给([0-9一二三四五六七八九十]{1,3}号)投了票")
_DENIED_VOTE = re.compile(r"(没(?:有)?|未曾)给([0-9一二三四五六七八九十]{1,3}号)投票")
_ELECTION = re.compile(r"警徽|竞选|选警长|上警|警长选举|选举警长|警选")
_UNCERTAIN = re.compile(
    r"[?吗]|是否|如果|假如|要是|可能|听说|据说|好像|不是|并非|打算|准备|将要|计划|明天|下一轮|"
    r'假设|万一|[“”「」"]'
)


def _round(event: dict) -> tuple[int, str]:
    if event["phase"] == "DAY_BADGE_ELECTION":
        return event["day"], "警长选举"
    return event["day"], "放逐加赛" if event["payload"].get("is_pk_vote") else "放逐"


def ballot_days(text: str, day: int) -> set[int]:
    days = {int(value) for value in re.findall(r"第(\d{1,3})天", text)}
    days.update(i for i, label in enumerate(_SEATS, 1) if f"第{label}天" in text)
    if "昨天" in text:
        days.add(day - 1)
    if "今天" in text:
        days.add(day)
    return days


def _scope(sentence: str, day: int, rounds: set[tuple[int, str]], first_person: bool) -> tuple[int, str] | None:
    election = bool(_ELECTION.search(sentence))
    pk = bool(re.search(r"加赛|pk", sentence, re.I))
    exile = "放逐" in sentence or pk
    if (exile and election) or ("选择了" in sentence and not election and "投" not in sentence):
        return None
    dates = ballot_days(sentence, day)
    if dates and (len(dates) != 1 or not day):
        return None
    eligible = {(d, r) for d, r in rounds if not dates or d in dates}
    if election:
        eligible = {(d, r) for d, r in eligible if r == "警长选举"}
    elif pk or "首轮" in sentence:
        eligible = {(d, r) for d, r in eligible if r == ("放逐加赛" if pk else "放逐")}
    elif exile or not first_person or "上轮" in sentence:
        eligible = {(d, r) for d, r in eligible if r != "警长选举"}
    if "上轮" in sentence and eligible:
        return max(eligible, key=lambda x: (x[0], x[1] == "放逐加赛"))
    return next(iter(eligible)) if len(eligible) == 1 else None


def _valid_weight(event: dict) -> bool:
    weight = (event.get("payload") or {}).get("vote_weight", 1)
    return type(weight) in (int, float) and (weight == 1 or (event.get("phase") == "DAY_VOTE" and weight == 1.5))


def ballot_evidence(
    text: str, actor: str, aliases: dict[str, str], events: list[dict] | tuple, day: int
) -> tuple[list[str], list[str], bool]:
    """A missing ballot is never proof. Resolve the round before looking up its voter."""
    votes = [
        event
        for event in events
        if event.get("type", "VOTE_CAST") == "VOTE_CAST"
        and event.get("visibility", "public") == "public"
        and event.get("phase") in ("DAY_VOTE", "DAY_BADGE_ELECTION")
        and _valid_weight(event)
        and event.get("id")
        and event.get("day")
        and (not day or event["day"] <= day)
        and (event.get("payload") or {}).get("voter_id")
        and event["payload"].get("target_id")
    ]
    if not aliases or not re.search(r"票|投|选择了|voted", text, re.I):
        return [], [], False
    rounds = {_round(vote) for vote in votes}
    people = {**aliases, "我": actor}
    label = r"(?<![0-9一二三四五六七八九十])(?:" + "|".join(map(re.escape, sorted(people, key=len, reverse=True))) + ")"
    pattern = re.compile(rf"({label})\s*({VOTE_FACT.pattern})\s*({label})", re.I)
    supported, conflicts = [], []
    unverified = False
    for sentence in re.findall(r"[^。!?;\n]+[。!?;]?", normalize("NFKC", text)):
        if _UNCERTAIN.search(sentence):
            continue
        # Ellipsis after a first-person clause, e.g. “我没改票，昨天放逐没投他”。
        # Never infer the actor for a third party's report or a bare denial.
        sentence = re.sub(
            r"((?:^|,)我(?!(?:听|记得|以为|觉得|认为|说))[^,。:说]{0,16},)"
            r"(?=(?:昨天|今天|上轮)(?:放逐|警长选举|加赛)(?:确实|的确)?(?:没有|没|未曾)投)",
            r"\1我",
            sentence,
        )
        sentence = re.sub(r"(没(?:有)?|未曾)投(?=[0-9一二三四五六七八九十]{1,3}号)", r"\1投给", sentence)
        sentence = _GIVEN_VOTE.sub(r"投给了\1", sentence)
        sentence = _DENIED_VOTE.sub(r"\1投给\2", sentence)
        for statement in _PARTICIPATION.finditer(sentence):
            action = statement["action"]
            if not statement["neg"] and not re.search(r"了|昨天|上轮|当时|之前|确实|的确", statement[0]):
                continue
            scope = _scope(sentence, day, rounds, first_person=True)
            own = [v for v in votes if _round(v) == scope and v["payload"]["voter_id"] == actor]
            if len(own) != 1:
                unverified = True
            elif (action == "弃票") != bool(statement["neg"]):
                conflicts.append(own[0]["id"])
            # 确认参投只能排除弃票矛盾，不能当成已经解释了投票对象。
        for match in pattern.finditer(sentence):
            # A reported statement may be followed by the speaker's own correction.
            lead = sentence[: match.start()]
            if (
                match[1] == "我"
                and lead.rstrip().endswith(",")
                and not re.search(r"(?:说|声称|转述|宣称|指控),$", lead)
            ):
                lead = ""
            if re.search(r"说|声称|转述|宣称|指控|怀疑|以为|觉得|认为|记得|猜测", lead):
                continue
            source, verb, destination = match.groups()
            voter, target = people[source], people[destination]
            if not voter or not target:
                continue
            denied = "没" in verb or "未曾" in verb
            prefix = sentence[: match.start()]
            if re.search(r"(?:没有|没有其他|暂无|缺少)证据(?:支持|证明)|无法证明|建议|希望", prefix):
                continue
            recorded = re.search(r"(?:根据明票|明票显示|明票记录)[:, ]*$", prefix)
            if (
                not denied
                and not recorded
                and verb.endswith(("投给", "投向"))
                and not re.search(r"昨天|之前|上轮|第\d+天", sentence)
            ):
                continue
            scope = _scope(sentence, day, rounds, "我" in (source, destination))
            candidates = [v for v in votes if _round(v) == scope and v["payload"]["voter_id"] == voter]
            if len(candidates) != 1:
                # Do not treat a missing ballot as a contrary vote. In particular,
                # campaign speakers normally sit out the election.
                if voter == actor and not denied and ("票" in verb or "投" in verb):
                    unverified = True
                continue
            ballot = candidates[0]
            agrees = (ballot["payload"]["target_id"] == target) != denied
            (supported if agrees else conflicts).append(ballot["id"])
    return list(dict.fromkeys(supported)), list(dict.fromkeys(conflicts)), unverified


def public_ballots(request: DecisionRequest) -> list[dict]:
    """Use the same public records for dialogue and repair, even after memory compaction.

    Only the public phase reducer's votes survive the recent window. Older snapshots
    retain the event sequence, not its id. Use a scoped reference for live correction
    only. Post-game scoring still needs the actual event id from the replay.
    """
    info = request.information_state
    memory = (info.private_memory or ({},))[0]
    recent = {e["seq"] for e in info.visible_history if e.get("seq")}
    rows = [e for e in info.visible_history if e.get("visibility") == "public" and e.get("type") == "VOTE_CAST"]
    for summary in memory.get("public_phase_summaries") or []:
        for vote in summary.get("votes") or []:
            seq = vote.get("seq")
            if type(seq) is not int or seq <= 0 or seq in recent:
                continue
            rows.append(
                {
                    "seq": seq,
                    "id": f"public-seq:{seq}",
                    "type": "VOTE_CAST",
                    "visibility": "public",
                    "day": summary.get("day"),
                    "phase": summary.get("phase"),
                    "payload": vote,
                }
            )
    return [event for event in rows if _valid_weight(event)]


def check_spoken_ballots(request: DecisionRequest, speech: str) -> tuple[dict[str, str], bool]:
    """Return evidence ids to the audit trail, seat-only corrections to the speaker."""
    info = request.information_state
    players = [*(info.observation.get("players") or []), info.observation.get("self_player") or {}]
    seats = {p["id"]: p["seat"] for p in players if p.get("id") and p.get("seat")}
    events = public_ballots(request)
    _, conflicts, unverified = ballot_evidence(
        speech,
        request.actor.actor_id,
        player_aliases(players),
        events,
        info.observation.get("day") or request.domain_metadata.get("day") or 0,
    )
    facts = {}
    for event in events:
        if event.get("id") not in conflicts:
            continue
        source, target = event["payload"]["voter_id"], event["payload"]["target_id"]
        if source in seats and target in seats:
            day, label = _round(event)
            facts[event["id"]] = f"第{day}天{label}，{seats[source]}号投给了{seats[target]}号"
    return facts, unverified
