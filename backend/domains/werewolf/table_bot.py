"""快速局的本地策略。只读当前玩家的决策请求，不接触主持人状态。"""

import re
from collections import Counter
from random import Random

from backend.agent_harness.contracts import ActionOption
from backend.agent_harness.contracts import DecisionRequest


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
        if "我是预言家" in text or "我跳预言家" in text:
            claims.add(speaker)
            for seat in re.findall(r"验了(\d+)号，是好人", text):
                cleared.add(by_seat.get(int(seat)))
            for seat in re.findall(r"查杀(\d+)号", text):
                suspects.add(by_seat.get(int(seat)))
        for number in re.findall(r"(?:怀疑|查杀|票给|投|出|归票|质疑)\s*(\d{1,2})\s*号", text):
            accused = by_seat.get(int(number))
            if accused in others and speaker != accused:
                pressure[accused] += 1.0 if event["day"] == day else 0.3
                if "查杀" in text:
                    pressure[accused] += 1.6
                recent.append((speaker, accused))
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
    target = max(others, key=scores.get) if others else me["id"]
    n = seats[target]
    if options[0].action_type == "talk":
        positives = [pid for pid, wolf in checks.items() if wolf and pid in others]
        if (
            positives
            and kind != "BADGE_SPEECH"
            and any(
                e["payload"].get("actor_id") == me["id"]
                and "查杀" in e["payload"].get("speech", "")
                and e["day"] == day
                for e in info.visible_history
            )
        ):
            speech = f"我不改口，今天出{seats[positives[-1]]}号。请记好谁在最后分票。"
        elif positives:
            speech = f"我是预言家，查杀{seats[positives[-1]]}号。今天先出他，明天看跟票。"
        elif kind == "LAST_WORDS":
            speech = f"我走以后请盯一下{n}号。明天回看今天的票型，别只听归票。"
        elif kind == "SHERIFF_CLOSING":
            speech = f"我来归票{n}号。不同意的人请把理由留在票型里。"
        elif me["role"] == "Seer" and checks:
            speech = f"我是预言家，昨晚验了{seats[list(checks)[-1]]}号，是好人。今天我更怀疑{n}号。"
        elif pack and kind == "BADGE_SPEECH" and rng.random() < 0.55:
            speech = f"我跳预言家，昨晚验到{n}号是狼。警徽给我，明晚再验一个。"
        elif kind == "BADGE_SPEECH":
            speech = rng.choice(
                [
                    f"我上警是想先定个方向。{n}号，如果有两个人跳预言家，你信谁？",
                    f"警徽给我，我会把每轮票型记下来。先听{n}号怎么聊。",
                    f"我不急着站边，先让有信息的人报查验。{n}号你别着急跟票。",
                    f"我想带队，先说好，没人给证据我就重点看{n}号。",
                ]
            )
        elif view["phase"] == "DAY_PK_SPEECH":
            speech = f"我不认这个票数。我怀疑{n}号，大家再想想谁最希望我出局。"
        elif target in suspects and not pack:
            speech = f"我想先验证查杀，票给{n}号。如果翻出来是好人，明天就得重新看预言家了。"
        elif target in votes and rng.random() < 0.65:
            speech = f"{n}号上轮把票给{seats[votes[target]]}号，理由呢？这轮我先投{n}号。"
        elif recent and rng.random() < 0.55:
            speaker, accused = recent[-1]
            if accused == target:
                speech = f"我和{seats[speaker]}号的判断一样，今天我也怀疑{n}号，想听回应。"
            else:
                speech = f"{seats[speaker]}号想出{seats[accused]}号，我保留意见。我更怀疑{n}号。"
        else:
            speech = rng.choice(
                [
                    f"我想听{n}号解释一下，你觉得谁跟谁是同一边的？",
                    f"我先投{n}号。后面如果有人能把逻辑讲通，我愿意改票。",
                    f"我怀疑{n}号。别急着跟我，先各自报一个怀疑的人。",
                    f"现在最难判断的是{n}号。今晚预言家可以去验一下。",
                    f"先别把身份全交了。我会把票给{n}号，看看还有谁这么想。",
                    f"我对{n}号有点不放心，尤其想听听警长的判断。",
                ]
            )
        return options[0], speech
    targets = [o for o in options if o.parameters.get("target_id")]
    if not targets:
        return options[0], ""
    if kind == "WITCH":
        save = next((o for o in options if o.action_type == "witch_save"), None)
        if save and (day == 1 or save.parameters["target_id"] == me["id"] or rng.random() < 0.7):
            return save, ""
        poison = [o for o in targets if o.action_type == "witch_poison"]
        if day < 2 or not poison or rng.random() > 0.5:
            return options[0], ""
        targets = poison
    elif kind == "DIVINE":
        targets = [o for o in targets if o.parameters["target_id"] not in checks] or targets
    elif kind == "WOLF_TEAM_VOTE":
        if rng.random() < 0.55:
            targets = [o for o in targets if o.parameters["target_id"] in claims] or targets
        return rng.choice(targets), ""
    elif kind == "BOOM":
        if rng.random() > (0.65 if pressure[me["id"]] else 0.13):
            return options[-1], ""
    elif kind in {"GUARD", "TRANSFER_BADGE", "BADGE_ELECTION"}:
        trusted = [o for o in targets if o.parameters["target_id"] in (pack or claims)]
        return rng.choice(trusted or targets), ""
    return max(targets, key=lambda o: scores.get(o.parameters["target_id"], 0)), ""
