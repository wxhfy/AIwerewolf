"""快速局的本地策略。只读当前玩家的决策请求，不接触主持人状态。"""

import json
import re
from collections import Counter
from pathlib import Path
from random import Random

from backend.agent_harness.contracts import ActionOption
from backend.agent_harness.contracts import DecisionRequest
from backend.domains.werewolf.table_roleplay import Temperament
from backend.domains.werewolf.table_roleplay import clearance
from backend.domains.werewolf.table_roleplay import numbers

# 只认句首或分句开头的直接表态，避免把“不投 3 号”“聊聊投 4 号的事”算作指控。
_STANCE = re.compile(
    r"(?:^|[，。！？；、,.!?;])\s*(?:这轮|今天)?(?:我(?:的|来|先|更|还是|也|会把)?|先)?"
    r"(怀疑|质疑|查杀|票给|投|出|归票|想出|票先压在)\s*(\d{1,2})\s*号"
)


# Normalize only an explicit first-person report in the bot's own copy.
# Keep the spoken line, the journal and all earlier replay versions unchanged.
_REPORT = re.compile(
    r"^我[是跳]预言家[。，,:：\s]*我?(?:昨[晚夜]|首夜|第[一二三四五六七八九十\d]+夜)?我?"
    r"((?:查验|验|查)[了过出到]?)?\s*(\d{1,2})\s*号[，,\s]*(?:结果)?是?(查杀|金水|好人|狼人?)(?=[。！!，,；;]|$)"
)


def report_text(text: str, version: int) -> str:
    if version < 8:
        return text
    if re.search(
        r"(?:如果|假如|要是|[说“「])\s*我[是跳]预言家|^我[是跳]预言家。?[^。！!]*[？?]|撤回|说错|收回|口误|不对", text
    ):
        return re.sub(r"我[是跳]预言家。?[^。！!？?]*", "", text)
    if not (claim := _REPORT.match(text)):
        return text
    verb, seat, result = claim.groups()
    if not verb and result not in ("查杀", "金水"):
        return text
    report = f"验了{seat}号，是好人" if result in ("金水", "好人") else f"查杀{seat}号"
    return "我是预言家，" + report + text[claim.end() :]


def public_stance(text: str, version: int = 7) -> int | None:
    # Reuse the direct-statement grammar for selectable public evidence.
    calls = _STANCE.findall(report_text(numbers(text), version))
    return int(calls[-1][1]) if calls else None


_VOUCH = re.compile(r"(?:^|[，。！？；、,.!?;])\s*(?:这轮|今天)?我(?:先|愿意|想|来)?(?:保|力保|信)\s*(\d{1,2})\s*号")
_LINES = json.loads(Path(__file__).with_name("table_lines.json").read_text(encoding="utf-8"))


_DECLARE = re.compile(r"(?:^|[，。！？；、,.!?;])\s*(?:我(?:今天|这轮)?|今天|这轮)(?:投|票给)\s*(\d{1,2})\s*号")


class _Debate:
    """Rebuild one seat's public evidence, never carry state across requests."""

    def __init__(self):
        self.stated: dict[tuple[int, str], str] = {}
        self.broken: dict[str, tuple[str, str]] = {}
        self.refuted: dict[str, str] = {}
        self.pointed: dict[str, str] = {}
        self.accusers: dict[str, set[str]] = {}
        self.witnesses: dict[str, set[str]] = {}
        self.vouches: dict[str, set[str]] = {}
        self.shield: dict[str, str] = {}
        self.exposed: dict[str, str] = {}
        self.spoken: set[str] = set()
        self.my_pledge: str | None = None

    def hear(self, event, day, me, by_seat, text=None):
        data = event["payload"]
        speaker, text = data["actor_id"], data["speech"] if text is None else text
        current = event["day"] == day
        if current:
            self.spoken.add(speaker)
        for number in _VOUCH.findall(text):
            backed = by_seat.get(int(number))
            if backed and speaker != backed:
                self.vouches.setdefault(backed, set()).add(speaker)
                if current:
                    self.shield[backed] = speaker
        key = event["day"], speaker
        if data.get("kind") == "pledge":
            self.stated[key] = data["target_id"]
            if speaker == me and current:
                self.my_pledge = data["target_id"]
        elif event["phase"] == "DAY_SPEECH":
            # Hold everyone to the first definite call. A suspicion is not a promise.
            for number in _DECLARE.findall(text):
                named = by_seat.get(int(number))
                if named and speaker != named:
                    self.stated.setdefault(key, named)

    def check_vote(self, day, voter, candidate):
        said = self.stated.get((day, voter))
        if said and said != candidate:
            self.broken[voter] = (said, candidate)

    def reveal(self, exiled, camp):
        if camp == "wolf":
            for actor in self.vouches.get(exiled, ()):
                self.exposed[actor] = exiled
        else:
            for actor in self.accusers.get(exiled, ()):
                self.refuted[actor] = exiled

    def adjust(self, value, pid, me, pack):
        if pid in self.accusers.get(me["id"], ()) and pid not in pack:
            # Even a villager knows that a check calling them a wolf was made up.
            # Wolves can also contest a genuine result to defend themselves.
            value += 7 if pack else 14
        if not pack:
            # Trust is provisional. The public flip can implicate the defender.
            if pid in self.exposed:
                value += 3.4
            defender = self.shield.get(pid)
            if (
                defender
                and defender not in self.refuted
                and defender not in self.exposed
                and defender not in self.broken
            ):
                value -= 1.6 if me["seat"] % 3 != 1 else 0.45
            if self.shield.get(me["id"]) == pid:
                value -= 0.85
        if pid in self.refuted:
            value += 11
        if pid in self.broken:
            value += 2.4
        if self.pointed.get(pid) == me["id"]:
            value += 1.8 if me["seat"] % 3 == 0 else 0.6
        if pid in pack:
            value -= 12
        return value

    def reaction(self, me, target, checks, seats):
        n = seats[target]
        line = None
        if target in self.exposed and target not in self.refuted:
            line = f"{n}号，你保过的{seats[self.exposed[target]]}号翻狼了。那天你为什么那么信他？我投{n}号。"
        elif target in self.refuted:
            line = f"{seats[self.refuted[target]]}号翻的是好人。{n}号，那张查杀你怎么解释？我投{n}号。"
        elif target in self.broken:
            before, after = self.broken[target]
            line = f"{n}号，你说投{seats[before]}号，最后却投了{seats[after]}号。谁让你改的？"
        elif self.my_pledge and not checks.get(target):
            if target != self.my_pledge:
                line = f"我改主意了。刚才报的{seats[self.my_pledge]}号先放一放，我投{n}号。"
            else:
                line = f"刚才问我那票，我还认。{n}号，要不要趁现在回我一句？"
        elif not checks and me in self.shield:
            ally = seats[self.shield[me]]
            line = f"{ally}号，谢你替我说话。但我得自己选，我怀疑{n}号。"
        elif not checks and target in self.shield and self.shield[target] != me:
            line = f"{seats[self.shield[target]]}号保了{n}号。凭什么？这两个人的票我要放在一起看。"
        elif self.pointed.get(target) == me and not checks:
            line = f"{n}号，刚才你点我。要是我翻了好人，你明天准备怎么聊？我投{n}号。"
        return line

    def answer(self, rng, me, target, seats, checks, votes, suspects, promised):
        reason, v, w = "open", None, None
        if checks.get(target):
            reason = "caught"
        elif target in self.accusers.get(me, ()):
            reason = "deny"
        elif target in self.refuted:
            reason, v = "refuted", self.refuted[target]
        elif target in self.broken:
            reason = "broken"
            v, w = self.broken[target]
        elif promised == target:
            reason = "promise"
        elif self.pointed.get(target) == me:
            reason = "counter"
        elif target in suspects:
            reason = "suspect"
        elif target in votes:
            reason, v = "voted", votes[target]
        elif target in self.pointed:
            reason, v = "push", self.pointed[target]
        elif target not in self.spoken:
            reason = "quiet"
        return rng.choice(_LINES[reason]).format(n=seats[target], v=seats.get(v), w=seats.get(w))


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
    ballot = None
    ballots = {}
    disproved = set()
    previous_attack = None
    cleared = set()
    suspects = set()
    evidence = Counter()
    recent = []
    promised = None
    version = request.domain_metadata.get("bot_version", 2)
    debate = _Debate() if version >= 3 else None
    witnesses = debate.witnesses if debate else {}
    personality = Temperament(me["seat"], info.visible_history, day) if version >= 5 else None
    pledge = options[0].action_type in {"pledge", "retort"}
    legacy = request.domain_metadata.get("bot_version") == 1
    revealed = None if legacy else request.domain_metadata.get("revealed_idiot")
    for event in info.visible_history:
        data = event["payload"]
        if data.get("kind") == "wolf_attack_tally" and event["day"] == day - 1:
            previous_attack = data.get("target_id")
        if data.get("kind") == "seer_result":
            checks[data["target_id"]] = data["is_wolf"]
        if event["type"] == "VOTE_CAST" and event["phase"] == "DAY_VOTE":
            voter, candidate = data["voter_id"], data["target_id"]
            votes[voter] = candidate
            if version >= 7:
                key = event["day"], bool(data.get("is_pk_vote"))
                if ballot != key:
                    ballot = key
                    ballots.clear()
                ballots[voter] = candidate
            if debate and not data.get("is_pk_vote"):
                debate.check_vote(event["day"], voter, candidate)
        if data.get("revealed_camp"):
            exiled = data["player_id"]
            if debate:
                debate.reveal(exiled, data["revealed_camp"])
            if version >= 7 and data["revealed_camp"] == "wolf":
                disproved.add(exiled)
                disproved.update(witnesses.get(exiled, ()))
            # Keep last spoken-about votes, but score only the decisive ballot.
            decided = ballots if ballot and ballot[0] == event["day"] else {}
            for voter, candidate in (decided if version >= 7 else votes).items():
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
        if personality:
            text = report_text(numbers(text), version)
        if debate:
            debate.hear(event, day, me["id"], by_seat, text)
        claims_seer = "我是预言家" in text or "我跳预言家" in text
        if claims_seer:
            claims.add(speaker)
            for seat in re.findall(r"验了\s*(\d{1,2})\s*号[，,]\s*是好人", text):
                named = by_seat.get(int(seat))
                if version < 7:
                    cleared.add(named)
                elif named and named != speaker:
                    witnesses.setdefault(named, set()).add(speaker)
        for verb, number in _STANCE.findall(text):
            accused = by_seat.get(int(number))
            if accused not in seats or speaker == accused:
                continue
            if personality:
                personality.remember(speaker, accused, event["day"])
            pressure[accused] += 1.0 if event["day"] == day else 0.3
            if verb == "查杀":
                pressure[accused] += 1.6
                if claims_seer:
                    suspects.add(accused)
                    if debate:
                        debate.accusers.setdefault(accused, set()).add(speaker)
            if event["day"] != day:
                continue
            if debate:
                debate.pointed[speaker] = accused
            if speaker != me["id"]:
                recent.append((speaker, accused))
            elif verb not in {"怀疑", "质疑", "查杀"} and event["phase"] in {
                "DAY_SPEECH",
                "DAY_SHERIFF_CLOSING",
                "DAY_PK_SPEECH",
            }:
                promised = accused
    if debate:
        # A disproved public claim no longer protects its author or condemns another player.
        disproved.update(debate.refuted)
        suspects = {pid for pid, authors in debate.accusers.items() if authors - disproved}
        if version >= 7:
            cleared = {pid for pid, authors in witnesses.items() if authors - disproved}
            claims.difference_update(disproved)
    scores = {pid: rng.random() * 2.5 + min(pressure[pid], 3) * rng.uniform(0.25, 1.25) for pid in others}
    for pid in others:
        if not pack:
            scores[pid] += evidence[pid]
            if pid in suspects:
                scores[pid] += 6
            if pid in cleared or pid in claims:
                scores[pid] -= 3.5
        if debate:
            scores[pid] = debate.adjust(scores[pid], pid, me, pack)
            if personality:
                scores[pid] += personality.bias(pid, pressure[pid], debate)
        if pid in checks:
            scores[pid] += 20 if checks[pid] else -10
        if pid in pack:
            scores[pid] -= 8
        if votes.get(pid) == me["id"]:
            scores[pid] += 0.8
        if pid in claims and me["role"] == "Seer":
            scores[pid] += 10
    # 翻牌是公开事实。狼人仍可将已明牌的好人作为夜袭目标。
    if revealed in scores and (pledge or not pack or kind == "VOTE" or options[0].action_type == "talk"):
        scores[revealed] = float("-inf")
    target = max(others, key=scores.get) if others else me["id"]
    challenged = debate and target in debate.accusers.get(me["id"], ()) and target not in pack
    if personality and options[0].action_type == "retort":
        seat, line = personality.retort(
            promised or target, others, debate, votes, checks, suspects, claims, pack, revealed, version=version
        )
        if not personality.calls:
            line += f"我投{seat}号。"
        return next(o for o in options if o.parameters["target_id"] == seat), line
    if pledge and debate:
        if (
            promised in others
            and promised != revealed
            and not checks.get(target)
            and target not in debate.refuted
            and not challenged
        ):
            target = promised
        choice = next(o for o in options if o.parameters["target_id"] == target)
        return choice, debate.answer(rng, me["id"], target, seats, checks, votes, suspects, promised)
    if challenged and kind == "VOTE":
        promised = target
    if personality and personality.position and view["phase"] != "DAY_PK_SPEECH":
        # The last reply guides the vote. The original pledge remains in the audit.
        debate.my_pledge = personality.position
    if debate and debate.my_pledge in others:
        my_pledge = debate.my_pledge
        # A subsequent accusation or a new lead can break a promise. A wolf under
        # pressure may move to a more popular alternative to save its own seat.
        switch = target != my_pledge and (
            challenged
            or target in debate.refuted
            or checks.get(target)
            or (target in suspects and my_pledge not in suspects and not pack)
            or (pack and pressure[me["id"]] and pressure[target] > pressure[my_pledge])
        )
        if not switch:
            target = my_pledge
        promised = target
    if options[0].action_type == "talk":
        if debate and kind == "TALK" and view["phase"] == "DAY_SPEECH":
            if personality and not checks:
                if personality.plan and personality.plan[:2] == ("gold", me["id"]) and not pack & claims:
                    partner = personality.plan[2]
                    if partner in others:
                        used = {
                            _signature(e["payload"].get("speech", "")) for e in info.visible_history if e["day"] == day
                        }
                        return options[0], clearance(
                            me["seat"], seats[partner], seats[target] if target not in pack else None, used
                        )
                line = personality.speak(target, others, claims, pack, debate, votes, suspects, recent)
                if line and not any(
                    e["day"] == day and _signature(e["payload"].get("speech", "")) == _signature(line)
                    for e in info.visible_history
                ):
                    return options[0], line
            if challenged and not checks:
                n = seats[target]
                if pack and not (pack & claims) and not (personality and personality.plan) and rng.random() < 0.65:
                    return options[0], f"{n}号先别急着要我的命。我跳预言家，查杀{n}号。今天就在我们俩里选。"
                line = rng.choice(_LINES["deny"]).format(n=n)
            else:
                line = debate.reaction(me["id"], target, checks, seats)
            if line and not any(
                e["day"] == day and _signature(e["payload"].get("speech", "")) == _signature(line)
                for e in info.visible_history
            ):
                return options[0], line
        return options[0], _speak(
            request, rng, target, seats, checks, votes, claims, pack, suspects, recent, personality
        )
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
        if personality and personality.intent:
            agreement = next((o for o in targets if o.parameters["target_id"] == personality.intent), None)
            if agreement:
                return agreement, ""
        proposal = request.domain_metadata.get("pack_proposal")
        if proposal and rng.random() < (0.86 if proposal in claims else 0.58):
            agreement = next((o for o in targets if o.parameters["target_id"] == proposal), None)
            if agreement:
                return agreement, ""
        if version >= 7 and day > 1 and len(seats) in {8, 10, 12}:
            # Public setup includes a guard. A previous miss can warrant a repeat
            # attack; wolves never see whether the guard or the witch intervened.
            safe = [o for o in targets if o.parameters["target_id"] not in claims - {previous_attack}]
            pool = safe or targets
            targets = [o for o in pool if o.parameters["target_id"] in cleared | {previous_attack}] or pool
        elif rng.random() < 0.55:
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
        if version >= 4 and not pack and kind in {"TRANSFER_BADGE", "GUARD"}:
            # An unverified claim cannot outweigh a public contradiction or our own check.
            avoid = set(debate.refuted) | set(debate.accusers.get(me["id"], ()))
            avoid.update(pid for pid, is_wolf in checks.items() if is_wolf)
            if kind == "TRANSFER_BADGE":
                avoid.add(votes.get(me["id"]))
            avoid.difference_update(confirmed)
            viable = [o for o in targets if o.parameters["target_id"] not in avoid]
            if not viable and kind == "TRANSFER_BADGE":
                return next(o for o in options if not o.parameters.get("target_id")), ""
            targets = viable or targets
        trusted = [o for o in targets if o.parameters["target_id"] in (pack or confirmed or claims)]
        return rng.choice(trusted or targets), ""
    return max(targets, key=lambda o: scores.get(o.parameters["target_id"], 0)), ""


def _signature(text: str) -> str:
    return re.sub(r"\d+", "#", text)


def _speak(request, rng, target, seats, checks, votes, claims, pack, suspects, recent, personality):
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
    # With just a single good check, quieter seers can wait for a rival to claim.
    wait = (
        request.domain_metadata.get("bot_version", 2) >= 3
        and day == 1
        and not claims
        and seats[me] % 3 != 0
        and kind == "TALK"
        and view["phase"] == "DAY_SPEECH"
    )
    if checks and not wait and (kind != "SHERIFF_CLOSING" or me not in claims):
        last = next(reversed(checks))
        if checks[last]:
            return f"我验的是{seats[last]}号，确实是狼，可惜已经出局了。现在我怀疑{n}号。"
        if me not in claims or not any("验了" in line for line in mine & today):
            if request.domain_metadata.get("bot_version", 2) >= 7:
                return clearance(seats[me], seats[last], n if target not in checks else None, today)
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
        if pack and not (pack & claims) and not (personality and personality.plan) and rng.random() < 0.55:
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
