"""快速局的本地策略。只读当前玩家的决策请求，不接触主持人状态。"""

import re
from collections import Counter
from random import Random

from backend.agent_harness.contracts import ActionOption
from backend.agent_harness.contracts import DecisionRequest

# 只认句首或分句开头的直接表态，避免把“不投 3 号”“聊聊投 4 号的事”算作指控。
_STANCE = re.compile(
    r"(?:^|[，。！？；、,.!?;])\s*(?:这轮|今天)?(?:我(?:的|来|先|更|还是|也|会把)?|先)?"
    r"(怀疑|质疑|查杀|票给|投|出|归票|想出|票先压在)\s*(\d{1,2})\s*号"
)


def choose_move(request: DecisionRequest, options: list[ActionOption], rng: Random) -> tuple[ActionOption, str]:
    info = request.information_state
    view = info.observation
    me = view["self_player"]
    kind = request.domain_metadata["request_kind"]
    day = view["day"]
    pack = {p["id"] for p in view["known_wolves"]}
    others = [p["id"] for p in view["players"] if p["alive"] and p["id"] != me["id"]]
    seats = {p["id"]: p["seat"] for p in view["players"]}
    by_seat = {v: k for k, v in seats.items()}
    checks = {}
    pressure = Counter()
    claims = set()
    votes = {}
    cleared = set()
    suspects = set()
    evidence = Counter()
    recent = []
    promised = None
    legacy = request.domain_metadata.get("bot_version") == 1
    revealed = None if legacy else request.domain_metadata.get("revealed_idiot")
    for event in info.visible_history:
        data = event["payload"]
        if data.get("kind") == "seer_result":
            checks[data["target_id"]] = data["is_wolf"]
        if event["type"] == "VOTE_CAST" and event["phase"] == "DAY_VOTE":
            votes[data["voter_id"]] = data["target_id"]
        if data.get("revealed_camp"):
            exiled = data["player_id"]
            for voter, candidate in votes.items():
                if candidate == exiled:
                    evidence[voter] += -2.5 if data["revealed_camp"] == "wolf" else 0.55
                elif data["revealed_camp"] == "wolf":
                    evidence[voter] += 1.5
        if event["type"] != "CHAT_MESSAGE":
            continue
        text = data["speech"]
        speaker = data["actor_id"]
        if legacy:
            if "我是预言家" in text or "我跳预言家" in text:
                claims.add(speaker)
                for seat in re.findall(r"验了(\d+)号，是好人", text):
                    cleared.add(by_seat.get(int(seat)))
                for seat in re.findall(r"查杀(\d+)号", text):
                    suspects.add(by_seat.get(int(seat)))
            for number in re.findall(r"(?:怀疑|查杀|票给|投|出|归票|质疑)\s*(\d{1,2})\s*号", text):
                accused = by_seat.get(int(number))
                if accused in seats and speaker != accused:
                    pressure[accused] += 1.0 if event["day"] == day else 0.3
                    if "查杀" in text:
                        pressure[accused] += 1.6
                    if speaker != me["id"] and event["day"] == day:
                        recent.append((speaker, accused))
            continue
        claims_seer = "我是预言家" in text or "我跳预言家" in text
        if claims_seer:
            claims.add(speaker)
            for seat in re.findall(r"验了\s*(\d{1,2})\s*号[，,]\s*是好人", text):
                cleared.add(by_seat.get(int(seat)))
        for verb, number in _STANCE.findall(text):
            accused = by_seat.get(int(number))
            if accused not in seats or speaker == accused:
                continue
            pressure[accused] += 1.0 if event["day"] == day else 0.3
            if verb == "查杀":
                pressure[accused] += 1.6
                if claims_seer:
                    suspects.add(accused)
            if event["day"] != day:
                continue
            if speaker != me["id"]:
                recent.append((speaker, accused))
            elif verb not in {"怀疑", "质疑", "查杀"} and event["phase"] in {
                "DAY_SPEECH",
                "DAY_SHERIFF_CLOSING",
                "DAY_PK_SPEECH",
            }:
                promised = accused
    scores = {pid: rng.random() * 2.5 + min(pressure[pid], 3) * rng.uniform(0.25, 1.25) for pid in others}
    for pid in others:
        if not pack:
            scores[pid] += evidence[pid]
            if pid in suspects:
                scores[pid] += 6
            if pid in cleared or pid in claims:
                scores[pid] -= 3.5
        if pid in checks:
            scores[pid] += 20 if checks[pid] else -10
        if pid in pack:
            scores[pid] -= 8
        if votes.get(pid) == me["id"]:
            scores[pid] += 0.8
        if pid in claims and me["role"] == "Seer":
            scores[pid] += 10
    # 翻牌是公开事实。狼人仍可将已明牌的好人作为夜袭目标。
    if revealed in scores and (not pack or kind == "VOTE" or options[0].action_type == "talk"):
        scores[revealed] = float("-inf")
    target = max(others, key=scores.get) if others else me["id"]
    if options[0].action_type == "talk":
        return options[0], _speak(request, rng, target, seats, checks, votes, claims, pack, suspects, recent)
    targets = [o for o in options if o.parameters.get("target_id")]
    if not targets:
        return options[0], ""
    if kind == "VOTE" and promised and promised != revealed:
        # 兑现本轮最后一次明确报票。加赛只允许在新的合法候选人里选。
        for option in targets:
            if option.parameters["target_id"] == promised:
                return option, ""
    if kind == "WITCH":
        save = next((o for o in options if o.action_type == "witch_save"), None)
        if save and (day == 1 or save.parameters["target_id"] == me["id"] or rng.random() < 0.7):
            return save, ""
        poison = [o for o in targets if o.action_type == "witch_poison" and o.parameters["target_id"] != revealed]
        if day < 2 or not poison or rng.random() > 0.5:
            return options[0], ""
        targets = poison
    elif kind == "DIVINE":
        targets = [o for o in targets if o.parameters["target_id"] != revealed] or targets
        targets = [o for o in targets if o.parameters["target_id"] not in checks] or targets
    elif kind == "WOLF_TEAM_VOTE":
        if rng.random() < 0.55:
            targets = [o for o in targets if o.parameters["target_id"] in claims] or targets
        return rng.choice(targets), ""
    elif kind == "BOOM":
        if rng.random() > (0.65 if pressure[me["id"]] else 0.13):
            return options[-1], ""
        if legacy:
            return max(targets, key=lambda o: scores.get(o.parameters["target_id"], 0)), ""
        opponents = [o for o in targets if o.parameters["target_id"] not in pack]
        if not opponents:
            return options[-1], ""
        targets = [o for o in opponents if o.parameters["target_id"] in claims] or opponents
    elif kind in {"GUARD", "TRANSFER_BADGE", "BADGE_ELECTION"}:
        confirmed = {pid for pid, is_wolf in checks.items() if not is_wolf and not legacy}
        if revealed:
            confirmed.add(revealed)
        trusted = [o for o in targets if o.parameters["target_id"] in (pack or confirmed or claims)]
        return rng.choice(trusted or targets), ""
    return max(targets, key=lambda o: scores.get(o.parameters["target_id"], 0)), ""


def _signature(text: str) -> str:
    return re.sub(r"\d+", "#", text)


def _speak(request, rng, target, seats, checks, votes, claims, pack, suspects, recent):
    info = request.information_state
    view = info.observation
    me = view["player_id"]
    day = view["day"]
    kind = request.domain_metadata["request_kind"]
    n = seats[target]
    # 同一天不同座位也不照读一张台词。优先回应实际发生的查验、质疑和票型。
    today, mine = set(), set()
    for event in info.visible_history:
        if event["type"] != "CHAT_MESSAGE":
            continue
        data = event["payload"]
        key = _signature(data["speech"])
        if event["day"] == day:
            today.add(key)
        if data["actor_id"] == me:
            mine.add(key)

    def fresh(lines):
        available = [line for line in lines if _signature(line) not in today]
        return rng.choice([line for line in available if _signature(line) not in mine] or available or lines)

    live = {p["id"] for p in view["players"] if p["alive"]}
    positives = [pid for pid, wolf in checks.items() if wolf and pid in live]
    if positives:
        wolf = seats[positives[-1]]
        return fresh(
            [
                f"我是预言家，查杀{wolf}号。等会儿看看谁要保他。",
                f"我的验人没变。先出{wolf}号，别分票。",
                f"查杀{wolf}号，这一票出了就知道我说的是真是假。",
                f"记一下，{wolf}号是我验出来的狼，别把这条漏了。",
            ]
            if me in claims
            else [f"我是预言家，查杀{wolf}号。等会儿看看谁要保他。"]
        )
    if checks and (kind != "SHERIFF_CLOSING" or me not in claims):
        last = next(reversed(checks))
        if checks[last]:
            return f"我验的是{seats[last]}号，确实是狼，可惜已经出局了。现在我怀疑{n}号。"
        if me not in claims or not any("验了" in line for line in mine & today):
            return f"我是预言家，昨晚验了{seats[last]}号，是好人。" + (
                f"今天我更怀疑{n}号。" if target not in checks else "先听听其他人的意见。"
            )
    if kind == "LAST_WORDS":
        return fresh(
            [
                f"我走了。明天要是还没人问{n}号，我这票就白投了。",
                f"遗言就一句，回头看谁在替{n}号说话。",
                f"我最放不下的是{n}号。明天记得把今天的票翻出来看看。",
            ]
        )
    if kind == "SHERIFF_CLOSING":
        return fresh(
            [
                f"我来归票{n}号。要分票的，明天给个理由。",
                f"听完一圈，我还是想出{n}号。跟不跟这票，你们自己定。",
            ]
        )
    if kind == "BADGE_SPEECH":
        if pack and not (pack & claims) and rng.random() < 0.55:
            if request.domain_metadata.get("bot_version") == 1:
                return f"我跳预言家，昨晚验到{n}号是狼。警徽给我，明晚再验一个。"
            return f"我跳预言家，查杀{n}号。警徽给我，明晚再验一个。"
        return fresh(
            [
                f"我上警是想先定个方向。{n}号，要是有人对跳，你信谁？",
                f"警徽给我，我会把每轮票型记下来。先听{n}号怎么聊。",
                f"我不急着站边，先让有信息的人报查验。{n}号别急着跟票。",
                f"我想拿警徽。要是没人报查验，{n}号，你先说说打算怎么投。",
            ]
        )
    lines = []
    if view["phase"] == "DAY_PK_SPEECH":
        lines += [
            f"平票我就再说一次，我怀疑{n}号。想想谁最巴不得我走。",
            f"再给我留一天吧。先投{n}号，明天我第一个交代。",
            f"刚才投我的人，谁能把理由说清楚？我这轮出{n}号。",
        ]
    if target in suspects and not pack:
        lines += [
            f"我想先验证查杀，票给{n}号。要是好人，明天就得找预言家算账了。",
            f"{n}号被查杀了。要是你有身份，现在得说了。",
            f"我先信这次查验。今天投{n}号，明天再看是谁在保他。",
        ]
    if target in votes:
        v = seats[votes[target]]
        lines += [
            f"{n}号上次投了{v}号，理由呢？这轮我先投{n}号。",
            f"我翻了下票，{n}号当时点的是{v}号。你现在还认这票吗？",
            f"先别带偏了，我就想听{n}号聊聊投{v}号的事。",
        ]
    if recent:
        speaker, accused = recent[-1]
        a, b = seats[speaker], seats[accused]
        if accused == me:
            lines += [
                f"{a}号，你点我总得有个理由吧？我的票给{n}号。",
                f"我听见{a}号在怀疑我了。我没什么好藏的，先说说{n}号吧。",
            ]
        elif accused == target:
            lines += [
                f"我跟{a}号想到一块去了。{n}号，你怎么说？",
                f"{a}号刚才提到的{n}号，也是我想投的人。",
            ]
        elif speaker != target:
            lines += [
                f"{a}号想出{b}号，我保留意见。我更怀疑{n}号。",
                f"我先不跟{a}号。比起{b}号，{n}号更值得查。",
            ]
    openers = [
        f"我想听{n}号说说，谁和谁像是同一边的？",
        f"我先投{n}号。后面谁说服了我，我就改票。",
        f"我怀疑{n}号。别急着跟我，各自报一个名字。",
        f"最难判断的是{n}号，今晚有人能验一下吗？",
        f"先别把身份全交了。我会把票给{n}号，看看还有谁这么想。",
        f"我对{n}号有点不放心，想听听大家怎么说。",
        f"有没有人愿意保{n}号？没有的话我就定了。",
        f"{n}号，你要是坐我这个位置，今天会出谁？",
        f"我的票先压在{n}号这里，等最后再定。",
        f"我只问{n}号一句，今晚你最怕谁出局？",
        f"别让狼跟着混票了。我自己选，投{n}号。",
        f"要我选一个的话，就{n}号吧。说实话还拿不准。",
    ]
    return fresh(lines if any(_signature(line) not in today for line in lines) else openers)
