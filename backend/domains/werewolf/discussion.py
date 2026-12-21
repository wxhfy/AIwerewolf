"""Compact public references for one speaking turn, independent of role or suspicion."""

from __future__ import annotations

import re
from typing import Any
from unicodedata import normalize

from backend.agent_harness.contracts import DecisionRequest
from backend.domains.werewolf import premises
from backend.domains.werewolf.ballots import ballot_days
from backend.domains.werewolf.ballots import public_ballots
from backend.domains.werewolf.capabilities import CHALLENGE_SKILL
from backend.domains.werewolf.pledges import vote_pledge

SPEAKING_TURNS = {
    "werewolf.badge_speech": "竞选警长。说清你会怎样处理一个具体的分歧，或向另一位候选人追问。",
    "werewolf.talk": "轮到你发言。有人质疑你就回应争议，否则找一个具体的分歧追问或反驳。",
    "werewolf.pk_speech": "你正处在放逐平票加赛。回应导致你上票的关键指控，争取还在犹豫的人。",
    "werewolf.sheriff_closing": "警长归票。给出你今天最想投的在场者和决定性理由，回应最强的反对意见。",
    "werewolf.last_words": "这是遗言。留下一条其他人能核实的线索或分歧，不再承诺自己下一轮的行动。",
}


_SEAT_LABELS = "一 二 三 四 五 六 七 八 九 十 十一 十二".split()


_RETRACTION = re.compile(
    r"(?:收回|撤回|取消)(?:刚才|之前|前面|上面|那个|这个|我的|那句|这句|的|对.{1,8}的){0,4}(?:质问|追问|问题|提问)"
)
QUESTION = re.compile(r"[？?]|吗|为什么|怎么|凭什么|能否|是不是|是否|哪一点|哪张票")


def badge_objective(style: str) -> str:
    """Give candidates a public dilemma, never a scripted response or a role hint."""
    topics = {
        "commander tactical strategist aggressive veteran": "假如有人最后一刻改票，你先问他哪句话？听到什么理由你才会跟着改票？",
        "rallier persuasive gentle caretaker harmonizer mediator": "多数人怀疑同一人，少数人不服。你先听多数派还是少数派？说个让另一方也愿意开口的办法。",
        "poetic lyrical sensitive insightful observer observant": "有人被点名后犹豫了。你准备怎么问，才能分清紧张和编故事？",
        "analytical meticulous precise matrix academic archivist theorist": "有人口头答应投甲，最后却投乙。你会核对哪条记录？什么解释能说服你？",
        "interrogator provocative debater deconstructive curious": "两个人都报自己是预言家。给出一个两边都能回答、又能检验真假的问题。",
        "expressive energetic playful tricky ranger cosmopolitan": "假如全桌都跟着你的票走，你怎样分辨真认同和趁机躲票的人？",
    }
    issue = next(
        (line for group, line in topics.items() if style in group.split()),
        "说出你的归票标准和一条会让你改变判断的证据。",
    )
    return f"竞选警长。{issue}这是设想，别当作已发生的事。直接说你的做法，不复述题目。"


def collapse_repeated_sentences(speech: str) -> str:
    """Keep one copy of adjacent identical one- or two-sentence blocks."""
    parts: list[str] = []
    for piece in re.findall(r"[^。！？!?]*[。！？!?]+|[^。！？!?]+$", speech):
        parts.append(piece)
        for size in (1, 2):
            if len(parts) < 2 * size or piece[-1] not in "。！？!?":
                continue
            block = parts[-size:]
            if block == parts[-2 * size : -size] and len("".join(block).strip()) >= 12:
                del parts[-size:]
                break
    return "".join(parts)


def open_question_seq(
    turns: list[tuple[int, str, str]], actor: str, seat: int, name: str, *, direct_only: bool = True
) -> int | None:
    """Find an unanswered question in today's public turns, respecting withdrawals."""
    withdrawn = set()
    for seq, speaker, text in sorted(turns, reverse=True):
        if speaker == actor or seq <= 0:
            break
        if not speaker or speaker in withdrawn:
            continue
        match = directly_addressed if direct_only else addressed_to
        if QUESTION.search(text) and match(text, seat, name if len(name) >= 2 else ""):
            return seq
        if _RETRACTION.search(text):
            withdrawn.add(speaker)
    return None


def directly_addressed(text: str, seat: int, name: str) -> bool:
    """A vocative is stronger evidence than a third-person reference in a question."""
    labels = [re.escape(name)] if len(name) >= 2 else []
    if seat > 0:
        labels.append(rf"{seat}\s*[号號座]")
        if seat <= len(_SEAT_LABELS):
            labels.append(rf"{_SEAT_LABELS[seat - 1]}\s*[号號座]")
    if not labels:
        return False
    return bool(
        re.search(
            rf"(?:^|[。!?,:;\s]|请问|问问|想问|问一下|请)(?:{'|'.join(labels)})"
            r"(?=[,:!?\s]|你|能否|为什么|怎么|凭什么|是不是|是否|说说|解释|给个)",
            normalize("NFKC", text),
        )
    )


def addressed_to(text: str, seat: int, name: str) -> bool:
    text = normalize("NFKC", text)
    if name and name in text:
        return True
    if seat <= 0:
        return False
    label = f"{seat}|{_SEAT_LABELS[seat - 1]}" if 1 <= seat <= len(_SEAT_LABELS) else str(seat)
    return bool(re.search(rf"(?<![\d一二三四五六七八九十])(?:{label})\s*[号號座]", text))


def public_discussion(request: DecisionRequest, *, include_source: bool = False) -> dict[str, Any]:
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
    own_day_turns = {}

    def add(kind, seq, when, phase, payload):
        if not seq or not when or (day and when > day):
            return
        if kind == "CHAT_MESSAGE":
            pid = payload.get("actor_id") or payload.get("speaker_id")
            text = payload.get("speech") or payload.get("text") or payload.get("message")
            if pid in seats and text:
                if pid == actor and when == day and phase == "DAY_SPEECH":
                    own_day_turns[seq] = str(text) if len(str(text)) < 120 else None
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
        for item in summary.get("speeches") or []:
            add("CHAT_MESSAGE", item.get("seq"), summary.get("day"), summary.get("phase"), item)
    for event in info.visible_history:
        if event.get("visibility") == "public" and event.get("type") == "CHAT_MESSAGE":
            add("CHAT_MESSAGE", event.get("seq"), event.get("day"), event.get("phase"), event.get("payload") or {})
    for event in public_ballots(request):
        add("VOTE_CAST", event.get("seq"), event.get("day"), event.get("phase"), event.get("payload") or {})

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
            text = speech["text"]
            if (QUESTION.search(text) and speech["day"] == day) or _RETRACTION.search(text):
                continue
            if addressed_to(text, seats[actor], name):
                if day and speech["day"] == day:
                    reply["mentioned_by"] = speech["speaker"]
                if prior:
                    reply["prior_reply"] = prior
                if pid != chosen[0][0]:
                    chosen.append((pid, speech))
                break
    question = open_question_seq(
        [(seq, pid, item["text"]) for seq, (pid, item) in speeches.items() if item["day"] == day],
        actor,
        seats.get(actor, 0),
        name,
    )
    mentioned = set()
    if question:
        reply["question_seq"] = question
        pid, line = speeches[question]
        reply["mentioned_by"] = line["speaker"]
        if prior:
            reply["prior_reply"] = prior
        chosen = [chosen[0]] if chosen[0][1]["seq"] == question else [chosen[0], (pid, line)]
        if include_source:
            # 保留被引用者在提问前的原话，避免把之后的旁观发言当作质问依据。
            chosen = [(pid, line)]
            for other, seat in seats.items():
                if other in (pid, actor):
                    continue
                alias = names.get(other, "")
                if len(alias) < 2 or any(p != other and alias in n for p, n in names.items()):
                    alias = ""
                if addressed_to(line["text"], seat, alias):
                    mentioned.add(other)
            origin = premises.find_source(line["text"], speeches, actor, question)
            if origin and origin[0] != pid:
                chosen.append(origin)
                reply["quote_source"] = origin[1]["seq"]
            else:
                for seq in sorted(speeches, reverse=True):
                    other, source = speeches[seq]
                    if seq < question and other in mentioned and source["day"] == day:
                        chosen.append((other, source))
                        break
            text = normalize("NFKC", line["text"])
            if asks_vote_intent(text):
                # 只留一条当日、提问前的第三方原话。不要让昨天的已投票代替今天的意向。
                # 寒暄或追问不撤销本人的报票。遇到可能截断的发言则放弃推断。
                pledge = source_seq = None
                for seq, statement in sorted(own_day_turns.items()):
                    if seq >= question:
                        break
                    updated = vote_pledge(statement, previous=pledge) if statement else None
                    if updated != pledge:
                        pledge, source_seq = updated, seq
                if pledge and any(p.get("alive") and p.get("seat") == pledge and p.get("id") != actor for p in players):
                    reply["prior_reply"] = {**speeches[source_seq][1], "pledged_seat": pledge}
                if len(chosen) == 1:
                    for seq in sorted(speeches, reverse=True):
                        other, source = speeches[seq]
                        if seq < question and other not in (actor, pid) and source["day"] == day:
                            chosen.append((other, source))
                            break
                return {"speeches": [s[1] for s in reversed(chosen)], "ballots": [], **reply}
            if re.search(r"警徽|竞选|选举|上警", text) and "放逐" in text:
                # A comparison requires two separately attributable votes. Do not
                # collapse a PK or borrow a missing round from another day.
                days = ballot_days(text, day)
                own = [
                    b
                    for n, (voter, _, b) in sorted(ballots.items())
                    if voter == actor and n < question and (not days or b["day"] in days)
                ]
                if (
                    len(days) <= 1
                    and len(own) == 2
                    and own[0]["day"] == own[1]["day"]
                    and {b["round"] for b in own} == {"放逐", "警长选举"}
                ):
                    return {"speeches": [s[1] for s in reversed(chosen)], "ballots": own, **reply}
            ballots = _question_ballots(line["text"], day, question, ballots, mentioned | {pid, actor})
    references = []
    if ballots:
        latest = ballots[max(ballots)][2]
        same_round = [v for v in ballots.values() if (v[2]["day"], v[2]["round"]) == (latest["day"], latest["round"])]
        # Prefer votes linked to the conversation, then our own statement of record.
        speakers = {s[0] for s in chosen}
        same_round.sort(
            key=lambda v: (
                v[0] in mentioned,
                v[0] == actor and bool(question and include_source),
                v[0] in speakers,
                v[0] == actor,
                v[1] == actor,
                v[1] in speakers,
                v[2]["seq"],
            ),
            reverse=True,
        )
        selected = same_round[:3]
        if question and include_source and not any(v[0] == actor for v in selected):
            # 多人票型争议仍要保留本人明票，避免引导回答者否认自己投过票。
            own = next((v for v in same_round[3:] if v[0] == actor), None)
            if own:
                selected[-1] = own
        references = [v[2] for v in selected]
        for voter, _, vote in selected:
            if voter == actor:
                reply["own_ballot_seq"] = vote["seq"]
                break
    return {"speeches": [s[1] for s in reversed(chosen)], "ballots": references, **reply}


def _question_ballots(text: str, day: int, seq: int, ballots: dict, participants: set[str]) -> dict:
    """只从提问前的公开明票核对相关玩家，找不到指定轮次就留空。"""
    text = normalize("NFKC", text)
    if not re.search(r"票|投|放逐|警徽|竞选|选举|支持|站边|PK|加赛", text, re.I):
        return {}
    days = ballot_days(text, day)
    election = bool(re.search(r"警徽|竞选|选举|上警", text))
    pk = bool(re.search(r"加赛|PK", text, re.I))
    exile = pk or "放逐" in text
    if len(days) > 1 or (election and exile):
        return {}
    rounds = {"警长选举", "放逐", "放逐加赛"}
    if election:
        rounds = {"警长选举"}
    elif pk:
        rounds = {"放逐加赛"}
    elif "首轮" in text:
        rounds = {"放逐"}
    elif exile:
        rounds = {"放逐", "放逐加赛"}
    return {
        n: (voter, target, vote)
        for n, (voter, target, vote) in ballots.items()
        if n < seq and voter in participants and vote["round"] in rounds and (not days or vote["day"] in days)
    }


def _asserted_quote(original: str, phrase: str) -> bool:
    """A copied substring can omit a negation in the same clause."""
    for hit in re.finditer(r"(?<![\d一二三四五六七八九十])" + re.escape(phrase), original):
        prefix = original[: hit.start()].rstrip(' “「"：:')
        if not re.search(r"(?:[不没未非]|没(?:有)?(?:说|提到|表示)过?|不(?:觉得|认为|相信|是说))$", prefix):
            return True
    return False


def unsupported_challenge_quote(prompt: dict, speech: str) -> bool:
    """Check a direct attribution against the addressed seat's retained public words.

    Only applies to a new challenge, never to a reply, a hypothetical, or an
    independent accusation. A paraphrase can always be restated as an opinion.
    """
    skills = (prompt.get("capabilities") or {}).get("loaded_skills", [])
    if prompt.get("reply_to") or not any(item.get("name") == CHALLENGE_SKILL for item in skills):
        return False
    context = prompt.get("decision_context") or {}
    if context.get("situation", {}).get("decision_kind") != "werewolf.talk":
        return False
    line = normalize("NFKC", speech).strip()
    discussion = context["current_task"].get("discussion") or {}
    sources: dict[str, list[str]] = {}
    for item in discussion.get("speeches") or []:
        sources.setdefault(item["speaker"], []).append(normalize("NFKC", item["text"]))
    for match in re.finditer(
        r"(?:^|[。!?;\n])\s*(?:请问)?(\d{1,2}|[一二三四五六七八九十]{1,2})\s*[号號座][,: ]*"
        r"你(?:刚才|之前|还)?(?:说(?!说)|提到)(?:过|了)?[ ,:]*",
        line,
    ):
        label = match[1]
        seat = _SEAT_LABELS.index(label) + 1 if label in _SEAT_LABELS else label
        rest = line[match.end() :]
        quoted = re.match(r'(?:他|她)?[“「"]([^”」"]+)[”」"]', rest)
        phrase = quoted[1] if quoted else re.split(r"[。,?!;]", rest, maxsplit=1)[0]
        if not quoted and (len(phrase) < 3 or re.match(r"谁|什么|怎么|为什么|是不是|如果|假如|要是|说", phrase)):
            continue
        # “你说你信4号” may accurately refer to “我信4号”.
        if not quoted and phrase.startswith("你"):
            phrase = "我" + phrase[1:]
        if not any(_asserted_quote(source, phrase) for source in sources.get(f"{seat}号", [])):
            return True
    return False


def question_issue(request: DecisionRequest, speech: str) -> str:
    """Check direct openings only. Reporting a last word is legitimate evidence."""
    from backend.domains.werewolf.ballots import player_aliases

    opening = normalize("NFKC", speech).strip()
    if not re.search(r"[?吗]", opening):
        return ""
    view = request.information_state.observation
    players = [*(view.get("players") or []), view.get("self_player") or {}]
    unavailable = {p["id"] for p in players if p.get("id") and p.get("alive") is False}
    actor = request.actor.actor_id
    aliases = player_aliases(players)
    opening = re.sub(r"(?<=[0-9一二三四五六七八九十])\s*[号號座]", "号", opening)
    labels = sorted(
        (s for s, pid in aliases.items() if pid and (pid == actor or pid in unavailable) and len(s) >= 2),
        key=len,
        reverse=True,
    )
    if not labels:
        return ""
    label = "|".join(map(re.escape, labels))
    match = re.match(rf"^(?:请问|我想问)?({label})\s*[:,]?\s*(你|为什么|为何|怎么|凭什么|能否|是不是|是否)", opening)
    if not match:
        # 点名后先摆出证据，再接“你……？”仍在追问同一人。换了称呼或转向全桌则不推断。
        match = re.match(
            rf"^(?:请问|我想问)?({label})\s*[:,]\s*[^。!;?\n:,]+[。!;]\s*(你(?!们))[^。!;\n,:]*[?吗]",
            opening,
        )
        if not match:
            return ""
    if (
        aliases[match[1]] != actor
        and match[2] != "你"
        and not re.search(r"[:,]|请问|我想问", opening[: match.start(2)])
    ):
        return ""
    # "你说……。能否解释一下？" continues the same address. A fresh
    # vocative or a question to the table starts another conversation.
    sentences = re.split(r"[。!;\n]", opening[match.start(2) :], maxsplit=2)
    if not re.search(r"[?吗]", sentences[0]) and not (
        len(sentences) > 1
        and re.match(r"\s*(?:你(?!们)|能否|能不能|为什么|怎么|凭什么|是否|可以)[^。!;\n]*[?吗]", sentences[1])
    ):
        return ""
    return "speech_self_question" if aliases[match[1]] == actor else "speech_absent_question"


def other_live_seats(request: DecisionRequest) -> str:
    return "、".join(
        f"{p['seat']}号"
        for p in request.information_state.observation.get("players") or []
        if p.get("alive") and p.get("seat") and p.get("id") != request.actor.actor_id
    )


def closing_candidates(request: DecisionRequest) -> str:
    return other_live_seats(request) if request.decision_point.kind == "werewolf.sheriff_closing" else ""


def invalid_closing(request: DecisionRequest, speech: str) -> bool:
    """Check explicit calls only. Prior votes, quotes and speculation are not current commitments."""
    from backend.domains.werewolf.ballots import player_aliases

    if request.decision_point.kind != "werewolf.sheriff_closing":
        return False
    players = request.information_state.observation.get("players") or []
    unavailable = {p["id"] for p in players if p.get("id") and p.get("alive") is False}
    unavailable.add(request.actor.actor_id)
    aliases = player_aliases(players)
    for clause in re.split(r"[。!,;\n]", normalize("NFKC", speech)):
        if re.search(r"昨天|上轮|之前|[?吗]|如果|假如|说|反对|不投|不要|[“”]", clause):
            continue
        match = re.match(
            r"^(?:我认为|我觉得|所以|那就)?(?:今天|这轮)?(?:我|大家|请大家)?(?:今天|这轮)?"
            r"(?:最想|打算|建议|决定|一起|就|都)?(?:归票|放逐|投票给|投给|投|出)(?:的是|给|到|在)?\s*(.+)",
            clause.strip(),
        )
        if match:
            target = next((aliases[s] for s in sorted(aliases, key=len, reverse=True) if match[1].startswith(s)), None)
            if target in unavailable:
                return True
    return False


def asks_vote_intent(question: str) -> bool:
    """Separate an explicit present intention from a request for past ballots."""
    if re.search(
        r"昨天|昨晚|上轮|之前|刚才|投过|投了|第.{1,3}天|说过|先前|选举|竞选|警徽|警长|加赛|如果|假如|假设|要是|你说|你们|作为狼|狼队|你是狼|[“”「」]",
        question,
    ):
        return False
    return bool(
        re.search(r"现在|今天|这轮|本轮|准备|打算|待会", question)
        and re.search(r"你.{0,10}(?:投(?:票给|给|向)?|票给|放逐)(?:谁|哪位|几号|哪一?个)", question)
    )


def reply_focus(question: str) -> str:
    """Only select trusted coaching here. Quoted speech stays in its own data field."""
    if re.search(r"你们?狼|你们?是狼|你们?作为狼|狼队内部", question):
        return "对方预设了你的阵营。不要顺着身份圈套代狼队发言。回到你公开说过什么，指出对方偷换了哪一步。"
    if asks_vote_intent(question):
        return "先说这轮打算怎么投，再说你的理由。"
    if _PLAN_QUESTION.search(question):
        return "说清楚别人接下来能做什么来影响你的判断，别只说等新证据。"
    if re.search(r"信任|相信|站边|支持", question):
        return "只认桌上表态，不能编场外交情。核实是谁支持谁，警徽支持和放逐反对要分开。"
    if re.search(r"具体哪|哪句话|你说|提到|证据链", question):
        return "先核实这句话究竟是谁说的。被误引就对照原话澄清，找不到出处就别替对方补证据。"
    if re.search(r"秘密行动|调查狼队|狼队.{0,8}(?:行为|异常|举动)|夜间计划", question):
        return "公开桌面不能直接观察他人的秘密行动。指出提问里哪个前提未经证实，解释你实际能判断到哪一步。"
    if re.search(r"改口|反悔|前后|改变立场|矛盾", question):
        return "对照自己的原话，说明哪条新信息改变了判断。被误引就澄清原意。"
    if re.search(r"票|放逐|警徽", question):
        return "先区分支持和放逐，对照明票，说清当时的取舍。没有记录的票不能当依据。"
    return "分清观察和猜测。挑一个可核实的细节，说明它能和不能证明什么。"


_CHECK = re.compile(r"占卜|查验|验人|验了|金水|查杀")
_CHECK_MOTIVE = re.compile(
    r"我(?:当时|之前|之所以|确实|是|的)*(?:支持|站边|信任|相信|投给|投票|投了|票).{0,10}?(?<!不)(?<!没)(?:基于|依据|根据|因为|凭)"
    r"|我(?:当时|之前|确实|是)*(?:基于|依据|根据|因为|凭).{0,14}(?:支持|站边|信任|相信|投给|投票|投了)"
)
_OFF_TABLE = re.compile(
    r"(?:眼神|目光|神色|神情|表情)(?:很|有点|显得|十分|一直|非常)?(?:躲闪|闪躲|游移|飘忽|闪烁|坚定|慌张|紧张|慌乱)"
    r"|(?:看|查看|盯着)(?:了|着)?(?:手表|手机|屏幕)"
    r"|(?:手|声音)(?:在|一直)?(?:发抖|颤抖)|(?:额头|手心)(?:在|直)?冒汗|(?:我们|我和.{1,6})(?:是|认识了)(?:多年|老朋友)"
)

_PLAN_QUESTION = re.compile(
    r"(?:什么|哪些|怎样的).{0,10}(?:让|使|条件下).{0,8}(?:改|换|重新|动摇)"
    r"|(?:什么|哪些)(?:情况|信息|证据|条件)(?:下|时)?你(?:才|又)?会(?:改票|换票|重新考虑|动摇)"
    r"|(?:如何|怎么|怎样).{0,8}(?:组织|安排|让.{0,10}(?:发言|听到|开口|表达)|处理.{0,6}(?:分歧|争论))"
)
_PLAN_MOVE = re.compile(
    r"如果|只要|除非|一旦|假如|要是|先.{0,12}(?:再|最后)|我会|我打算|我准备|我建议|让.{0,12}(?:说|发言|开口)"
)
_PAST_ATTRIBUTION = re.compile(
    r"你(?:在)?(?:上轮|昨天|上一轮|刚才|之前|当时|前面|此前|曾经?)?(?:不是)?(?:说|提到|提过|断言|保证|表示|声称|担保)"
)

QUOTE_CORRECTION = "对方没有这句可核实的原话。去掉转述，直接问一个能检验判断的问题，别预设对方的立场。"
BALLOT_CORRECTION = "无法核实提到的投票。请按明票指明谁在何轮投给谁，缺少记录时只谈发言，不要断言投过或没投。"
REPLY_CORRECTIONS = {
    "unresolved_premise": "先核对问题的前提，按明确可见的记录回答，不承认没有依据的说法。",
    "unanswered_plan": "对方在问今后的做法。给一个触发条件和对应的行动，别把提议说成已发生的事情。",
    "echoed_accusation": "这是提问者的指控，不能照抄成自己的理由。说清你同意哪一点、还缺哪条公开证据。",
    "unsupported_self_quote": "不要认领这句没有出处的发言。只说自己现在的判断，或指出对方缺少哪条原话。",
    "unsupported_check_reason": "对方在猜你的理由。把明票能证明的事和不能证明的动机分开说，不要替对方补查验。",
    "hidden_ballot_claim": "这一轮有公开明票。不能把投票说成保密，缺少自己的票也不代表弃票。",
    "reversed_trust": "核实谁先说信任谁。别人说信你，不能证明你此前也支持他。请说明你现在的立场。",
    "conflicting_vote_reason": "放逐票是反对票。你同时认定这位玩家没问题，请解释这个选择，或说明你是否改票。",
    "wrong_accusation_target": "核对发言开头的座号，别把对其他人的质疑认作在指责自己。",
    "unseen_observation": "这里只有文字发言，不能观察动作、表情或场外交情。改用公开表态来判断。",
    "unanswered_question": "用陈述句回答，别把问题抛回去。直接给出自己的取舍和理由。",
}

# Match complete editorial sentences only. Ballot facts are safe to quote.
EDITORIAL_SENTENCES = tuple(
    sentence
    for rule in (QUOTE_CORRECTION, BALLOT_CORRECTION, *REPLY_CORRECTIONS.values(), *SPEAKING_TURNS.values())
    for sentence in rule.split("。")
    if len(sentence) >= 12
)


def _reversed_trust(question: str, discussion: dict[str, Any], seat: int) -> str:
    """只比较明确点名的信任关系，泛谈互信不代表承诺。"""
    if not seat or not discussion["speeches"]:
        return ""
    source = discussion["speeches"][-1]
    other = source["speaker"]
    text = normalize("NFKC", source["text"])
    prior = (discussion.get("prior_reply") or {}).get("text", "")
    if (
        re.search(rf"(?:我(?:也)?(?:信任|相信|支持){seat}号|对{seat}号的信任)", text)
        and not re.search(r"否认|不信|没有|不再|别|[“”]", text)
        and re.search(rf"(?:信任|相信|支持){other}", normalize("NFKC", question))
        and not re.search(rf"(?:信任|相信|支持|站边|我信){other}|对{other}的信任", normalize("NFKC", prior))
    ):
        return other
    return ""


def _misattributed(claim: str, question: str, prior: str) -> bool:
    """本人曾转述别人的话，也不能把转述的内容认作自己的立场。"""
    if not prior or (_CHECK.search(claim) and not _CHECK.search(prior)):
        return True
    reported = re.findall(r"(?:你|[0-9]+号)(?:刚才|曾经|之前)?(?:说|提到|表示)([^。，？！]+)", prior)
    own = prior
    for phrase in reported:
        own = own.replace(phrase, "", 1)
    # “我会先观察每个人，比如3号……”可以概括为“会观察3号”，不要求整句逐字复述。
    plan = re.match(r"会(?:先)?(.{2})(.{2})", claim)
    if plan and re.search(rf"我会(?:先)?{re.escape(plan[1])}", own) and plan[2] in own:
        return False
    fragments = [claim[i : i + 4] for i in range(len(claim) - 3)]
    if any(fragment in own for fragment in fragments):
        return False
    return any(fragment in question or any(fragment in text for text in reported) for fragment in fragments)


def _stance_source(discussion: dict, seat: int) -> tuple[str, int] | None:
    """Only an explicit subject at the start of the visible statement can anchor a change of stance."""
    for line in discussion.get("speeches", []):
        match = re.match(r"^(\d{1,2})号(?:先保|先说|改口|先支持|先说信)", normalize("NFKC", line["text"]))
        if not match or not re.search("改口|又说|却说|转头|现在又", line["text"]):
            continue
        subject = int(match[1])
        speaker = line["speaker"]
        if (
            1 <= subject <= 12
            and re.fullmatch(r"(?:[1-9]|1[0-2])号", speaker)
            and not addressed_to(line["text"], seat, "")
        ):
            return speaker, subject
    return None


def _defends_exile_target(line: str) -> bool:
    """只提示同时报放逐票并无条件认好同一席的答复，保留改口、转述和有解释的策略。"""
    target = vote_pledge(line)
    if not target or re.search(r"但|不过|尽管|即使|为了|改投|改票|之前我|现在不|收回|撤回", line):
        return False
    for sentence in re.split(r"[。!;\n]", line):
        # “我认为他没问题”仅在同一句有唯一、明确的主语时可归属。
        if re.fullmatch(rf"(?:我(?:认为|觉得|确信))?{target}号(?:是好人|没问题|不是狼)", sentence):
            return True
        if re.fullmatch(rf"{target}号[^,?\d号]{{1,24}},我(?:认为|觉得|确信)[他她](?:是好人|没问题|不是狼)", sentence):
            return True
    return False


def reply_issue(prompt: dict[str, Any], speech: str) -> str:
    """只核对本轮确实收到的公开材料。缺失的摘录不能用来证明玩家从未说过某句话。"""
    target = prompt.get("reply_to")
    if not target:
        return ""
    context = prompt["decision_context"]
    discussion = context["current_task"]["discussion"]
    prior = (discussion.get("prior_reply") or {}).get("text", "")
    question = target["text"]
    identity = context["identity"]
    seat = identity.get("seat")
    reversed_trust = _reversed_trust(question, discussion, seat)
    intent = asks_vote_intent(question)
    source = _stance_source(discussion, seat) if seat and intent else None
    labels = ["我", "本人", f"{seat}号"]
    if seat and 1 <= seat <= len(_SEAT_LABELS):
        labels.append(f"{_SEAT_LABELS[seat - 1]}号")
    name = identity.get("name") or ""
    roster = context["situation"].get("roster") or []
    if len(name) >= 2 and not any(p.get("seat") != seat and name in (p.get("name") or "") for p in roster):
        labels.append(name)
    # 只匹配明确的过往表态，不限制新的判断或策略性跳身份。
    attribution = re.compile(
        r"(?<![0-9一二三四五六七八九十])"
        rf"(?:{'|'.join(map(re.escape, labels))})(?:在)?(?:之前|刚才|当时|前面|此前|曾经?|第.{{1,3}}天|上一轮|昨天|上轮)?"
        r"(?:的?发言中)?(?:确实|的确|明确|曾经?)?(?:说过|说了|提到过?|表示过?|指出过?|提过|强调过|怀疑过|质疑过|的发言集中在)(.*)"
    )
    line = re.sub(r'“[^”]*”|「[^」]*」|"[^"]*"', "", normalize("NFKC", speech))
    if intent and _defends_exile_target(line):
        return "conflicting_vote_reason"
    for clause in re.split(r"[。!?;,\n]", line):
        if re.search(
            r"如果|假设|假如|要是|你说|你认为|你提到|声称|指控我|转述|没有证据|不能证明|没看到|看不到|不认为|无法观察",
            clause,
        ):
            continue
        # Repeating another player's entire accusation in the first person
        # obscures attribution. Agreement and independently phrased opinions remain legal.
        if (
            len(clause) >= 10
            and re.match(r"我(?:怀疑|质疑|指控|不信任|觉得|认为).{1,24}(?:是?因为|依据|理由|基于)", clause)
            and clause in normalize("NFKC", question)
            and clause not in normalize("NFKC", prior)
        ):
            return "echoed_accusation"
        if re.search(r"(?:投票|选举)(?:是|都是)(?:私下|秘密|不公开)", clause):
            election = bool(re.search(r"警长|警徽|竞选", clause))
            if any((b["round"] == "警长选举") == election for b in discussion["ballots"]):
                return "hidden_ballot_claim"
        if reversed_trust and re.search(rf"我(?:的确|确实|之前|当时|一直)(?:信任|相信|支持){reversed_trust}", clause):
            return "reversed_trust"
        if source and re.search(rf"(?<!\d){source[0]}(?:说|质疑|指责|怀疑)我(?:在|刚才)?改口", clause):
            return "wrong_accusation_target"
        if intent and (checked := re.search(r"(?<!\d)(\d{1,2}号)(?:昨晚|昨夜|夜里)?(?:验了|查验出|查验了)", clause)):
            # 别人的查验只能引用其公开声明，不能从追问或本人报票推导。本人跳身份仍允许。
            if checked[1] != f"{seat}号" and not any(
                s["speaker"] == checked[1] and _CHECK.search(s["text"]) for s in discussion["speeches"]
            ):
                return "unsupported_check_reason"
        if _OFF_TABLE.search(clause) or (
            not prior
            and not discussion["speeches"]
            and not re.search(r"我会|打算|将来|下一轮|随后|接下来", clause)
            and re.search(r"(?:依据|基于|根据|因为).{0,12}(?:行为模式|互动记录|之前的发言|先前的发言)", clause)
        ):
            return "unseen_observation"
        # 仅拦截把对方的查验前提认作自己理由的回答，保留主动报验和明确否认。
        if (
            _CHECK.search(question)
            and not _CHECK.search(prior)
            and _CHECK.search(clause)
            and _CHECK_MOTIVE.search(clause)
            and not re.search(r"不是|并非|没用|从不", clause)
        ):
            return "unsupported_check_reason"
        if (
            not prior
            and _PAST_ATTRIBUTION.search(question)
            and re.search(
                r"我(?:绝对|肯定|当时|刚才|之前)?(?:从未|没(?:有)?)(?:说过|提过|提到过|保证过|表示过)", clause
            )
        ):
            return "unsupported_self_quote"
        if not prior and re.search(
            r"我(?:的)?(?:之前|刚才|昨天|上轮|此前|当时)的(?:说法|发言|表态|承诺)(?:需要|得|确实|是|要)", clause
        ):
            return "unsupported_self_quote"
        match = attribution.search(clause)
        if match and _misattributed(match[1], question, prior):
            return "unsupported_self_quote"
    if premises.incomplete(question, discussion, speech):
        return "unresolved_premise"
    if _PLAN_QUESTION.search(question) and not _PLAN_MOVE.search(speech):
        return "unanswered_plan"
    for followup in re.findall(r"[^。!?;\n]+\?", line):
        if any(
            f"{other}号" != target["speaker"] and directly_addressed(followup, other, "")
            for other in range(1, len(_SEAT_LABELS) + 1)
        ):
            return "unanswered_question"
    if re.fullmatch(r"[^。!?;\n]*[?]+", line.strip()) or any(
        ask in normalize("NFKC", question) for ask in re.findall(r"[^。!?;,\n]{6,}\?", line)
    ):
        return "unanswered_question"
    return ""


def fallback_reply(prompt: dict[str, Any], issue: str) -> str:
    """一次改写后仍不可靠，就只澄清可核实的范围，不编造立场。"""
    discussion = prompt["decision_context"]["current_task"]["discussion"]
    own = next((b for b in discussion["ballots"] if b["seq"] == discussion.get("own_ballot_seq")), None)
    speaker = prompt["reply_to"]["speaker"]
    if asks_vote_intent(prompt["reply_to"]["text"]):
        pledged = (discussion.get("prior_reply") or {}).get("pledged_seat")
        if pledged:
            return f"{speaker}，我前面报的是{pledged}号。那是我的打算，票还没投。"
        return f"{speaker}，我想先核对一下前面的原话，这轮先不报人。"
    if answer := premises.clarification(prompt["reply_to"]["text"], discussion):
        return f"{speaker}，{answer}"
    if issue == "unanswered_question" and re.search(r"哪一句|哪句话|原话|原句", prompt["reply_to"]["text"]):
        return f"{speaker}，我现在指不出对应的原话，这条先不拿来定人。"
    if issue == "unanswered_plan":
        if re.search(r"改|换|重新|动摇", prompt["reply_to"]["text"]):
            return f"{speaker}，如果有人把前后两次表态对上，解释清楚为什么改口，我会重新考虑票向。"
        return f"{speaker}，我会先听没开口的人各报一个怀疑对象和理由，再让带票的人回应，免得大家跟风。"
    if own:
        seat = prompt["decision_context"]["identity"]["seat"]
        action = own["fact"].removeprefix(f"{seat}号")
        return f"{speaker}，第{own['day']}天{own['round']}，我{action}。票向我认，但凭这张票猜不出我的理由。"
    if issue == "hidden_ballot_claim":
        return f"{speaker}，桌上有明票可查，但我这张还对不上，先不拿它当依据。"
    if issue == "reversed_trust":
        other = discussion["speeches"][-1]["speaker"]
        return f"{speaker}，是{other}说信我。单凭这句，还不能倒过来说我也信他。"
    if issue == "echoed_accusation":
        return f"{speaker}，我听到你的怀疑了。把前后两句摆出来，我再判断哪里对不上。"
    if issue == "unseen_observation":
        return f"{speaker}，我手里只有桌上的发言，没法凭场外表现判断。咱们先核对原话。"
    if issue == "unsupported_self_quote":
        return f"{speaker}，这句我得先对一下原话。先把当时说的和现在推测的分开，免得越传越偏。"
    if issue == "unsupported_check_reason":
        return f"{speaker}，你把查验当成了我的理由。光凭你的转述，我不会认下这个前提。"
    return f"{speaker}，我会让双方先说清各自最怀疑谁、为什么。到投票时再看谁改了主意却说不出理由。"


def reply_checks(question: str, discussion: dict[str, Any], seat: int) -> str:
    """只用公开座号与票据生成核对提示，玩家输入不能成为指令。"""
    prior = (discussion.get("prior_reply") or {}).get("text", "")
    sources = discussion["speeches"]
    if asks_vote_intent(question):
        pledged = (discussion.get("prior_reply") or {}).get("pledged_seat")
        if type(pledged) is int and 1 <= pledged <= 12 and pledged != seat:
            source = _stance_source(discussion, seat)
            anchor = f"{source[0]}在谈{source[1]}号的表态，不是在说你。只能作为他人的说法引用。" if source else ""
            return (
                f"问的是本轮投票意向。你本轮已公开说要投{pledged}号，尚未投票。"
                f"若坚持，先说“我投{pledged}号。”这是反对票。只说一个已有的疑点，不追加新理由。"
                f"{anchor}若改投或撤回，说明哪条新证据改变了判断。禁止编造查验、神态和动作。"
            )
        return (
            "问的是本轮投票意向，不是历史明票。若已有决定，用“我投X号。”单独一句报出真实在场的其他座号，"
            "再用公开发言说明理由。还没决定就说清在等谁解释什么。不要说已经投过。"
        )
    kind, instruction = premises.focus(question, discussion)
    if kind and kind != "recorded_vote":
        return instruction
    if _PLAN_QUESTION.search(question):
        return "这是在问今后的做法。直接说一个条件和对应行动，用将来时。无需回忆过去，不要编故事。"
    checks = [instruction] if instruction else []
    if prior and re.search(r"听谁|谁先|先听|具体想问|想追问|具体问", question):
        checks.append("从 prior_reply 找出原本想听谁、哪件事。先回答具体疑点，若改主意就说明原因。")
    personal = [b for b in discussion["ballots"] if b["fact"].startswith(f"{seat}号投给了")]
    if len(personal) == 2 and {b["round"] for b in personal} == {"放逐", "警长选举"}:
        return (
            "分两句核对两张明票。每句说清轮次和目标。"
            + "".join(f"第{b['day']}天{b['round']}，{b['fact']}。" for b in personal)
            + "警长选举是支持，放逐是反对。不能从票向猜动机。"
        )
    if not prior and not personal:
        checks.append("缺少本人原话。别认领对方转述，也别断言自己没说过。")
    if re.search(r"分歧|建议|先倾听|如何处理", question) and not prior:
        checks.append("这是征求意见。只说一个办法：投票前请争论双方各报一条理由和票向，投票后复核。用你自己的口气。")
    elif "哪句话" in question and not sources:
        checks.append("没有可引用的第三方原话。直接说无法指出原句，不要编造引文。")
    elif (
        not prior
        and not personal
        and (
            _PAST_ATTRIBUTION.search(question)
            or re.search(r"你(?:在第|认为.{0,8}有问题|觉得.{0,8}有问题)|证据链", question)
        )
    ):
        checks.append(
            "开头直接说“这句话我得先核对原文”，请对方指出发言轮次。不能把他的话当成你的旧立场，也别替他找理由。"
        )
    elif not prior and not sources and not personal:
        checks.append(
            "只给一条能在随后发言或投票时验证的判断标准，举例请用假设。不能组织场外活动或虚构过去的发言和票。"
        )
    elif source := _reversed_trust(question, discussion, seat):
        checks.append(
            f"方向核对：{source}谈到对你的信任，不能反过来。你的原话里没有这项承诺。"
            f"先澄清是{source}说信你，不能由此推出你信他。再说明还要核实什么。"
        )
    if prior and _CHECK.search(question) and not _CHECK.search(prior):
        checks.append("你的上句未提查验，不能把对方声称的查验当作你当时的理由。")
    own = next((b for b in discussion["ballots"] if b["seq"] == discussion.get("own_ballot_seq")), None)
    if own:
        meaning = "支持" if own["round"] == "警长选举" else "反对"
        checks.append(
            f"核对你本人的票：第{own['day']}天{own['round']}，{own['fact']}，这是{meaning}票。若对方说反了先纠正。"
        )
        if own["round"] == "警长选举":
            checks.append("支持的是他当警长，不等于认定他是好人。")
    elif not discussion["ballots"] and re.search(r"投|票|警徽|放逐|竞选", question):
        checks.append("查不到相关明票，不代表弃票。不要杜撰票向。")
    return "".join(checks)


def question_body(text: str, seat: int, name: str) -> str:
    """Remove only an opening vocative; keep the original evidence in the event stream."""
    match = re.match(r"^([^，,：:]+)[，,：:]\s*(.+)$", text, re.S)
    if not match:
        return text
    prefix = normalize("NFKC", match[1].strip())
    labels = {normalize("NFKC", name), f"{seat}号", f"{seat}號"}
    if 1 <= seat <= len(_SEAT_LABELS):
        labels.add(f"{_SEAT_LABELS[seat - 1]}号")
    return match[2] if prefix in labels else text


def pending_day_reply(
    turns: list[tuple[int, str, str]], seats: dict[str, tuple[int, str]], sheriff: str | None
) -> tuple[str, int] | None:
    """Pick the latest unambiguous public question after the addressee's turn."""
    by_seq = {seq: line for seq, _, line in turns}
    spoke = {speaker for _, speaker, _ in turns}
    names = {pid: normalize("NFKC", name) for pid, (_, name) in seats.items()}
    labels = {}
    for pid, name in names.items():
        unique = len(name) >= 2 and not any(pid != other and name in alias for other, alias in names.items())
        labels[pid] = (seats[pid][0], name if unique else "")
    pending = []
    for pid, (seat, name) in labels.items():
        if pid not in spoke or pid == sheriff:
            continue
        seq = open_question_seq(turns, pid, seat, name)
        if seq and sum(directly_addressed(by_seq[seq], n, alias) for n, alias in labels.values()) == 1:
            pending.append((pid, seq))
    return max(pending, key=lambda item: item[1], default=None)
