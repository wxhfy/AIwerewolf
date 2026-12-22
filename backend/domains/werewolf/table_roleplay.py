"""V5 public temperaments, conversational memory and private wolf plans.

Only read events already visible to the speaker. Seat numbers are stable for
one table. No player profile or conversation is carried between matches.
"""

import json
import re
from pathlib import Path

PROFILES = json.loads(Path(__file__).with_suffix(".json").read_text(encoding="utf-8"))
_NUMBERS = ("零", "一", "二", "三", "四", "五", "六", "七", "八", "九", "十", "十一", "十二")
_CHINESE = re.compile(r"(十二|十一|[一二三四五六七八九十])(?=\s*号)")
_SEAT = re.compile(r"(?<!\d)(\d{1,2})\s*号")
_SUGGEST = re.compile(
    r"(?:^|[，,。；！!？?\s])(?:那|不如|要不|请|咱们|你|我们|我|一起|今天|这轮|跟我|能不能|建议|先|就|去)*(?:改投|改票给|改成|改出|投|出|换成|怀疑|质疑|票给|查杀)\s*(\d{1,2})\s*号"
)


def numbers(text):
    return _CHINESE.sub(lambda m: str(_NUMBERS.index(m[1])), text)


def profile(seat):
    return PROFILES[int(seat) - 1]


def clearance(actor, seat, suspect, used):
    """Real and claimed checks share the same voice and collision handling."""
    openings = [
        f"我是预言家，昨晚验了{seat}号，是好人。",
        f"我跳预言家。验了{seat}号，是好人。先把这张金水记下来。",
        f"我是预言家。我验了{seat}号，是好人。要推他的人，说说依据。",
    ]
    start = profile(actor)["resolve"] % len(openings)
    lines = openings[start:] + openings[:start]
    suffix = f"今天我更怀疑{suspect}号。" if suspect else "先听听其他人的意见。"
    choices = [line + suffix for line in lines]
    return next((line for line in choices if re.sub(r"\d+", "#", line) not in used), choices[0])


def council(order, actor, target, pack, claims):
    """Return private lines. Each reply is also that wolf's own intention."""
    if order == "plot":
        yield order, actor, target, f"今晚先考虑{target}号。你们怎么想？"
        for i, ally in enumerate(p for p in pack if p != actor):
            style = profile(ally)
            rival = next((p for p in claims if p != target), None)
            if rival and target not in claims and style["resolve"] >= 2:
                yield "intent", ally, rival, f"我不同意。{rival}号跳过预言家，再给他一晚太危险。"
            elif target in claims:
                yield "intent", ally, target, f"同意，{target}号跳过预言家。别让他再报验人。"
            elif i == 0:
                yield "intent", ally, target, f"行，我跟{target}号。天亮要是没人出局，先别急着聊他。"
            elif i == 1:
                yield "intent", ally, target, f"那就定{target}号。白天咱俩别一上来就互相认好。"
            else:
                yield "intent", ally, target, f"我也选{target}号。明天我会盯着谁先提用药。"
    elif order == "gold":
        yield "assign", next(p for p in pack if p != actor), target, f"明天请{actor}号跳预言家，给{target}号发金水。"
        yield order, actor, target, f"我来报。{target}号别急着认我，咱俩绑得太紧，翻一张就全露了。"
    elif order == "bluff":
        yield "assign", pack[0], target, f"请{actor}号明天跳预言家，给{target}号发查杀。"
        yield order, actor, target, f"我来跳。要是{target}号没活到白天，我就不报了。"
    else:
        defender = next(p for p in pack if p != target and p != actor)
        yield "assign", actor, target, f"明天帮{target}号说句话，别让他成了焦点。"
        yield order, defender, target, f"我来保{target}号。你们别跟着一起保，太显眼。"


class Temperament:
    def __init__(self, seat, history, day):
        self.voice = profile(seat)
        self.me = str(seat)
        self.day = day
        self.grievance = {}
        self.plan = self.intent = self.position = None
        self.calls = {}
        self.question = ""
        self.campaign_checks = set()
        self.last = None
        self.previous_reply = ""
        for e in history:
            data = e["payload"]
            kind, actor = data.get("kind"), data.get("actor_id")
            if e["type"] == "VOTE_CAST" and e["phase"] == "DAY_VOTE" and data["target_id"] == self.me:
                self.grievance[data["voter_id"]] = (e["day"], "投了我")
            if e["day"] != day:
                continue
            if e["type"] == "PRIVATE_INFO":
                if kind in {"bluff", "cover", "gold"}:
                    self.plan = (kind, actor, data["target_id"])
                if kind == "intent" and actor == self.me:
                    self.intent = data["target_id"]
            elif e["type"] == "CHAT_MESSAGE":
                self.question = numbers(data["speech"])
                if actor == self.me and e["phase"] == "DAY_BADGE_SPEECH":
                    self.campaign_checks.update(
                        str(int(n)) for n in re.findall(r"(?:查杀|查验|验了|验过)\s*(\d{1,2})\s*号", self.question)
                    )
                if kind in {"pledge", "retort"}:
                    self.last = actor
                    self.calls[actor] = data["target_id"]
                    if actor == self.me:
                        self.position = data["target_id"]
                        self.previous_reply = self.question

    def remember(self, actor, accused, day):
        if accused == self.me and (actor not in self.grievance or self.grievance[actor][0] < day):
            self.grievance[actor] = (day, "点过我")

    def bias(self, pid, pressure, debate):
        voice = self.voice
        value = min(pressure, 3) * voice["follow"]
        if pid in self.grievance and self.grievance[pid][0] < self.day:
            value += voice["grudge"]
        if debate.pointed.get(pid) == self.me:
            value += voice["counter"] - (1.8 if int(self.me) % 3 == 0 else 0.6)
        if voice["style"] in {"查账", "谨慎"} and pid in debate.broken:
            value += 3
        if voice["style"] == "护短":
            if pid in debate.shield:
                value -= 2
            if pid in debate.exposed:
                value += 3
        if self.plan and self.plan[0] == "bluff" and self.plan[2] == pid:
            value += 3
        return value

    def speak(self, target, others, claims, pack, debate, votes, suspects, recent):
        if self.plan:
            kind, actor, seat = self.plan
            if actor == self.me and seat in others:
                if kind == "bluff" and not pack & claims:
                    return f"我跳预言家，查杀{seat}号。今天我投{seat}号，敢保他的也说句话。"
                if kind == "cover":
                    return f"我保{seat}号。真想推他，先把依据说清楚。我更怀疑{target}号。"
        original = debate.stated.get((self.day, self.me))
        if self.position and original and original != self.position and self.position == target:
            return f"刚才我从{original}号改到了{target}号。谁觉得我在躲票，就冲我问。"
        if self.position and not original and target == self.position:
            return f"前面让我评理，我说的是{target}号。现在我还是这个判断。"
        if (
            target in debate.broken
            or target in debate.refuted
            or target in debate.exposed
            or self.position
            or target in debate.accusers.get(self.me, ())
        ):
            return None
        if self.voice["grudge"] >= 2 and target in self.grievance:
            day, verb = self.grievance[target]
            if day < self.day:
                return f"{target}号，第{day}天你{verb}。这笔账我还记着。今天我投{target}号。"
        if self.voice["counter"] >= 2 and debate.pointed.get(target) == self.me:
            return f"{target}号，点我可以，别躲。我投{target}号。你敢跟我上加赛吗？"
        if not (
            target in votes
            or target in suspects
            or target in debate.shield
            or self.me in debate.shield
            or (recent and recent[-1][1] == self.me)
        ):
            return self.voice["opening"].format(n=target)
        return None

    def retort(self, target, others, debate, votes, checks, suspects, claims, pack, revealed, *, version=5):
        """Answer a live challenge. We can change a stance but never erase a pledge."""
        q = self.question
        me = self.me
        named = [str(int(n)) for n in _SEAT.findall(q)]
        n = self.position or target
        subject = next((p for p in named if p != me), None)
        if not subject and self.last and self.last != me:
            subject = self.last
        focus = subject or n
        if (
            version >= 6
            and me in debate.accusers.get(focus, ())
            and re.search(r"竞选|警上|上警|警长发言", q)
            and re.search(r"突然|晚报|没报|不报|才报|为什么|何时|什么时候", q)
            and re.search(r"验|查杀", q)
        ):
            if focus in self.campaign_checks:
                return n, f"我在警上就报过{focus}号，翻竞选记录就能核对。"
            return n, f"我警上没报{focus}号的查验，白天才亮出来。你可以质疑我晚报，但我现在还认这张查杀。"
        if version >= 10 and named and re.search(r"如果|万一|要是|假如", q):
            who = named[0]
            if me in debate.accusers.get(who, ()) and re.search(r"好人|翻好|好牌|白牌", q):
                return n, f"{who}号的查杀是我报的。真翻了好人，明天就拿我开刀。你敢先把今天这票亮出来吗？"
            if me in debate.witnesses.get(who, ()) and re.search(r"翻(?:了|出|成|的)?狼|是狼", q):
                return n, f"{who}号的金水是我发的。他要是翻狼，你先来找我。可你怀疑他，总得说说哪句话有问题吧？"
        suggestion = _SUGGEST.search(q)
        rival = str(int(suggestion[1])) if suggestion else None
        explicit = checks.get(n) or n in debate.refuted or n in debate.accusers.get(me, ())
        quote = re.search(r"(?:说|报|承诺|答应)(?:过|好|的|要|是|想|会|今天|这轮|投|出|票给|给)*\s*(\d{1,2})\s*号", q)
        original = debate.stated.get((self.day, me))
        if quote and self.position and original:
            cited = str(int(quote[1]))
            prefix = f"我最先报的可不是{cited}号。" if cited not in {original, n} else ""
            if original != n:
                return n, f"{prefix}我先报的{original}号，后来改投{n}号。这一票我自己解释。"
            return n, f"{prefix}我当面报的是{n}号，现在没变。"
        if len(named) >= 2 and re.search(r"更信|信谁|更像|二选一|选谁|站谁|谁是狼", q):
            a, b = named[:2]
            if me in (a, b):
                other = b if a == me else a
                return n, f"{a}号和{b}号里有我，你让我怎么选？让{other}号先报票，我再跟他对。"
            if a in claims and b in claims and a in debate.accusers.get(b, ()) and b in debate.accusers.get(a, ()):
                return n, f"{a}号和{b}号互发查杀，至少有一个说谎。先让两人报下一晚验谁，明天核对。"
            if n in (a, b):
                return n, f"{a}号和{b}号里我更怀疑{n}号。" + self.evidence(n, debate, votes, checks, suspects)
            return n, f"为什么只在{a}号和{b}号里选？你先告诉我怎么排除{n}号。"
        if re.search(r"如果|万一|要是|假如", q) and re.search(r"好人|翻好|好牌|白牌", q):
            who = named[0] if named else n
            authors = debate.accusers.get(who, set()) - debate.refuted.keys()
            if authors:
                return n, f"要是{who}号翻好人，我会回头找报查杀的{min(authors, key=int)}号。你敢也留个判断吗？"
            if who != n:
                return n, f"就算{who}号翻了好人，也不能证明{n}号没问题。你觉得这两人有什么联系？"
        if rival and rival != n:
            if rival == me:
                return n, f"要我投自己？你先说说，为什么替{n}号解围？"
            if rival not in others or rival == revealed:
                return n, f"{rival}号不合适。还是说回{n}号，你替他解释得了吗？"
            strong = rival in debate.refuted or rival in debate.exposed or rival in debate.broken or rival in suspects
            if (
                not explicit
                and rival not in pack
                and checks.get(rival) is not False
                and (strong or (self.voice["resolve"] < 2 and n not in suspects))
            ):
                reason = self.evidence(rival, debate, votes, checks, suspects) if strong else "这票我本来就没把握。"
                return rival, f"{reason}{n}号先放一放，我改投{rival}号。你会跟吗？"
            return n, f"你让我改投{rival}号，可{n}号的事还没说清。" + self.evidence(n, debate, votes, checks, suspects)
        if re.search(r"改口|改票|变卦", q) and original and self.position and not re.search("昨天|上轮|上次", q):
            if original != n:
                return n, f"没错，我先报的{original}号，刚才改投了{n}号。我愿意为这票负责。"
            return n, f"你再听一次，我报的{n}号，没改过口。"
        if re.search(r"改票|改口|变卦|说好|反悔|昨天|上轮|上次|票型|投了|票投|投过", q):
            who = subject if subject and named and "你" not in q else me
            if who in debate.broken:
                before, after = debate.broken[who]
                return n, f"{who}号确实说投{before}号，开票是{after}号。这两张票不能混为一谈。今天我看{n}号。"
            if who in votes:
                return n, f"翻记录，{who}号上次投的是{votes[who]}号。今天我看{n}号。你觉得哪一票有问题？"
            if self.position and (self.day, me) in debate.stated and debate.stated[(self.day, me)] != n:
                return n, f"我开始报的是{debate.stated[(self.day, me)]}号，刚才改了。现在我看{n}号。"
            return n, f"还没有{who}号的放逐票，别把口头表态当成开票。我现在看{n}号。"
        if re.search(r"同意|站边|怎么看|认同|赞成|跟谁|信.{0,4}号|评理|说得对|跟他|跟她", q) and subject:
            call = self.calls.get(subject) or debate.pointed.get(subject)
            if call:
                if call == n:
                    return n, f"{subject}号和我都盯着{n}号。方向一样，不代表我信他。你怎么想？"
                return n, f"我不跟{subject}号。他点的是{call}号，我更怀疑{n}号。" + self.evidence(
                    n, debate, votes, checks, suspects
                )
            return n, f"我还没听见{subject}号明确点谁。先让他给个名字，再看是不是也盯着{n}号。"
        if re.search(r"查杀|查验|预言家|金水|验了|验人|对跳", q):
            if checks.get(n):
                return n, f"我是预言家，查杀{n}号。我可以拿自己这张牌担保。你敢和我一起投吗？"
            if focus in debate.refuted:
                return n, self.evidence(focus, debate, votes, checks, suspects) + f"今天我看{n}号。"
            authors = debate.accusers.get(focus, set()) - debate.refuted.keys()
            if authors:
                return (
                    n,
                    f"给{focus}号报查杀的是{min(authors, key=int)}号。先验这句话，别把跳身份当成了证据。我看{n}号。",
                )
            if focus in claims:
                return n, f"{focus}号是跳过预言家，可谁能替他证明？我还是想先听{n}号。"
            return n, f"我没听到能坐实{focus}号身份的查验。你要我信谁？这票我先留在{n}号。"
        if re.search(r"保|掩护|同伙|队友|一伙|包庇|站台|捞人", q):
            ally = debate.shield.get(focus)
            if ally:
                return n, f"刚才是{ally}号保了{focus}号。把他俩的票放一起看，别急着认成一伙。我看{n}号。"
            return n, f"我没听到有人明确保{focus}号。你说的是哪句话？我现在看{n}号。"
        if re.search(
            r"不投|别投|不要投|不出|先放|不跟|凭什么|为什么|理由|证据|依据|逻辑|如果|万一|要是|反对|解释|质疑|怀疑|甩锅",
            q,
        ):
            clue = self.evidence(n, debate, votes, checks, suspects)
            if rival == n:
                return n, f"你也点{n}号？那你先说自己的依据，咱俩对一遍。"
            if clue in self.previous_reply or re.search(r"如果|万一|要是", q):
                authors = debate.accusers.get(n, set()) - debate.refuted.keys()
                if version >= 10 and me in authors:
                    return n, f"{n}号的查杀是我报的。这话我不收回，你准备投谁？"
                if authors:
                    return n, f"要是{n}号翻好人，我会回头找报查杀的{min(authors, key=int)}号。你敢也留个判断吗？"
                return n, f"要是{n}号翻好人，明天先追我这票。可你光反问我，自己准备投谁？"
            return n, self.voice["doubt"] + clue
        if re.search("投谁|出谁|投哪|站哪|打算投|怀疑谁|投给谁|票给谁|票给哪", q):
            return n, self.evidence(n, debate, votes, checks, suspects) + (f"我投{n}号。" if self.calls else "")
        if subject and subject != n:
            return n, f"你提到{subject}号，想让我拿他和{n}号比什么，票还是发言？"
        return n, f"你问的是我为什么点{n}号，还是要我换人？给个具体的座号或票型吧。"

    def evidence(self, n, debate, votes, checks, suspects):
        if checks.get(n):
            return f"我是预言家，查杀{n}号。还要我怎么证明？"
        if n in debate.refuted:
            return f"{n}号报的查杀是{debate.refuted[n]}号，结果翻了好人。"
        if n in debate.exposed:
            return f"{n}号保过的{debate.exposed[n]}号翻狼了。"
        if n in debate.broken:
            before, after = debate.broken[n]
            return f"{n}号说投{before}号，却投了{after}号。"
        if n in suspects:
            author = min(debate.accusers[n] - debate.refuted.keys(), key=int)
            return f"{author}号给{n}号发了查杀。你更信谁？"
        if n in self.grievance:
            day, verb = self.grievance[n]
            return f"第{day}天{n}号{verb}。我想听他的理由，你替他答吗？"
        if n in votes:
            return f"{n}号上次投了{votes[n]}号。你能解释那票吗？"
        if n in debate.pointed:
            return f"{n}号点了{debate.pointed[n]}号。我想让他们两个当面聊。"
        if n not in debate.spoken:
            return f"{n}号今天还没开口。我在试他的反应，没说他一定是狼。"
        return f"我拿不出{n}号是狼的铁证。要是换你，你会投谁？"
