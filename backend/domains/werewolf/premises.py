"""Bounded checks on alleged facts in a public question. Never consult the moderator view."""

from __future__ import annotations

import re
from unicodedata import normalize


def _quote(text: str) -> str:
    match = re.search(
        r"(?:说过?|讲过?)[“「]?(.{5,60}?)[”」]?(?:的那个人|的人|的)?(?:是你|是不是你)", normalize("NFKC", text)
    )
    return match[1].strip() if match else ""


def find_source(question, speeches, actor, seq):
    phrase = _quote(question)
    if not phrase:
        return None
    sources = {}
    for n, (pid, line) in sorted(speeches.items()):
        if n >= seq:
            continue
        text = normalize("NFKC", line["text"])
        # Restrict to complete clauses. A substring might be negated, hypothetical or quoted.
        if any(part.strip().removeprefix("我") == phrase.removeprefix("我") for part in re.split(r"[。!?;\n]", text)):
            sources[pid] = line
    if len(sources) == 1 and actor not in sources:
        return next(iter(sources.items()))
    return None


def quote_author(question, discussion):
    seq = discussion.get("quote_source")
    if seq and _quote(question):
        return next((s["speaker"] for s in discussion["speeches"] if s["seq"] == seq), None)
    return None


_AUDIO = re.compile(r"音量|音调|声音|语速|声调|声线|嗓音")
_CLAIM = re.compile(r"你(?:之前|刚才|当时|曾经|亲口|已经)*(?:承认|承诺|保证|发誓)")
_CERTAIN = re.compile(r"你.{0,9}(?:认定|确定|确认|断定|肯定|坐实)([0-9一二三四五六七八九十]{1,2}号)")
_UNCERTAIN = re.compile(r"拿不准|还.{0,3}再看|不确定|不能确定|不急着|暂不|没定|存疑|未必")
_MOVE = re.compile(r"(?:如果|假如|只要|要是|假设).{1,45}你.{0,6}(?:改|换|投|动摇|重新)")
_COMPARE = re.compile(r"(?:怎么|怎样|如何).{0,6}(?:分辨|判断|区分|辨别)")
_VOTE = re.compile(r"放逐|加赛|警徽票|竞选时|昨天.{0,6}投")


def tentative_seat(question, prior):
    m = _CERTAIN.search(question)
    if m and _UNCERTAIN.search(prior):
        match = re.fullmatch(r"(?:[1-9]|1[012])号", m[1])
        if match and re.findall(r"[0-9一二三四五六七八九十]+号", prior) == [m[1]]:
            return m[1]
    return None


def _followup(question, prior):
    """Only carry a single explicit subject forward. A name in a nested claim need not be the subject."""
    if not re.search(r"谁.{0,6}先.{0,4}(?:说|解释)|先听谁|想问.{0,6}(?:什么|具体)|具体.{0,4}问", question):
        return ""
    seat = r"(?<![0-9])((?:[1-9]|1[012])号)"
    if explicit := re.search(r"(?:先听|先问|先让)" + seat, prior):
        return explicit[1]
    labels = set(re.findall(seat, prior))
    return next(iter(labels)) if len(labels) == 1 else ""


def _mentions(speech, seat):
    # A label like “2号” is not a reference to the player in seat 12.
    return bool(seat and re.search(r"(?<![0-9])" + re.escape(seat), normalize("NFKC", speech)))


def _disputed_ballot(prior):
    # The actor has described two accounts, not confirmed how anyone actually voted.
    return bool(re.search(r"(?:没|未)(?:看|见).{0,7}票.{0,15}(?:又|却|再|今天).{0,6}(?:看|见)", prior))


def focus(question, discussion):
    """Every instruction is fixed text or a seat label. Never interpolate untrusted quotations."""
    prior = (discussion.get("prior_reply") or {}).get("text", "")
    if author := quote_author(question, discussion):
        return "quoted_author", f"这句原话出自{author}。点出发言者，别冒认，不讨论自己的票。"
    if _AUDIO.search(question) and not re.search(r"假设|如果", question):
        return "audio_only", "只能看文字。说明没有声音信息，别猜任何人的音色或情绪。"
    if other := tentative_seat(question, prior):
        return "uncertain_stance", f"对方把保留意见说成了定论。明确说你对{other}仍有保留，别用查验作证。"
    if not prior and _CLAIM.search(question):
        return "missing_claim", "没有对应的本人原话。指出缺少出处，请对方给出原句，不能认领或断言从没说过。"
    if (
        not discussion.get("own_ballot_seq")
        and not discussion.get("ballots")
        and re.search(r"你.{0,4}(?:昨天|上轮|之前).{0,5}投过.{0,4}票", question)
    ):
        return "missing_ballot", "手里没有这张明票。不能从缺少记录推断投过或没投。"
    if subject := _followup(question, prior):
        if _disputed_ballot(prior):
            return "followup", f"问{subject}何时看见了那张票，核对前后两种说法。不要替他下结论。"
        return (
            "followup",
            "从 prior_reply 找出想请谁解释哪件事，用座号和具体疑点回答。若改主意就说原因，别把他的事说成自己做的。",
        )
    if _MOVE.search(question):
        return "conditional_vote", "直接说在这个条件下会不会改票，说明还要核对什么。不要编过去的票。"
    if _COMPARE.search(question) and re.search(r"预言家|查验|验了|验人", question):
        return (
            "compare_claims",
            "只能看公开说法。请双方各自报验人顺序、结果和依据，再找能核对的矛盾。你看不到别人的夜间操作。",
        )
    if (
        discussion.get("own_ballot_seq")
        and _VOTE.search(question)
        and not re.search(r"为何|为什么|理由|动机", question)
    ):
        return "recorded_vote", "先回答本人已经投给了几号，再处理提问里的推测。"
    return "", ""


def incomplete(question, discussion, speech):
    kind, cue = focus(question, discussion)
    if any(len(part) >= 9 and part in speech for part in cue.split("。")):
        return True
    if kind == "quoted_author":
        return not _mentions(speech, quote_author(question, discussion)) or bool(
            re.search(r"我(?:也|确实|当时)?说过|是我说的", speech)
        )
    if kind == "audio_only":
        return not re.search(
            r"文字|文本|听不[到见出]|没有音频|无法.{0,5}(?:听|声音)|没法听|没有声音|不提供声音", speech
        )
    if kind == "uncertain_stance":
        return not re.search(r"未|不|没|暂|保留|再看|还要|存疑|观察|犹豫", speech)
    if kind == "missing_ballot":
        return not re.search(r"(?:没有|缺|核对|看不到|没找到|确认不了).{0,7}(?:票据|明票|记录|票向|票型)", speech)
    if kind == "followup":
        prior = discussion["prior_reply"]["text"]
        times = re.findall(r"第[一二三四五六七八九十0-9]+[轮天夜](?:晚上)?|昨天晚上|昨晚", speech)
        quoted = re.findall(r"[‘“「]([^’”」]{2,})[’”」]", speech)
        if any(v not in prior and v not in question for v in times + quoted):
            return True
        subject = _followup(question, prior)
        if re.search(r"改主意|换个|改成|改问|改听|现在.{0,4}先听", speech):
            return False
        if not _mentions(speech, subject):
            return True
        return _disputed_ballot(prior) and (
            not re.search("票|看到|看见|见过", speech) or bool(re.search("没.{0,4}提|从未说|没有说过", speech))
        )
    if kind == "missing_claim":
        if re.search(r"我(?:没(?:有)?|从未)(?:明确|直接|公开)?(?:说过|提过|表示过|承诺|保证)", speech):
            return True
        if re.search(r"我(?:绝对|肯定)?(?:从没|从未|没(?:有)?在任何).{0,12}(?:说|提|承诺|保证|发誓|承认)", speech):
            return True
        return not re.search(r"出处|原话|原句|哪一?[句轮段]|记录|依据|没法核|不能证实|无法证实", speech) or bool(
            re.search(r"(?:确实|只是|我|我的确)(?:曾|有|也)?(?:提到|承诺|承认|保证|发誓|说过)", speech)
        )
    if kind == "conditional_vote":
        if not re.search(
            r"如果|假如|要是|除非|只要|一旦|即使|哪怕|即便|条件|这样|那就|那我|的话|真能|前提|解释清|能对上", speech
        ):
            return True
        return not re.search(
            r"(?:会|不|再|重新|还|考虑|仍|继续|暂缓|坚持|就).{0,7}(?:改票|换票|改投|改主意|投|动摇|支持|放弃|转向|保留|撤|坚持|票向)"
            r"|(?:重新考虑|改票|换票|改投|维持原判|坚持原来的选择)",
            speech,
        )
    if kind == "compare_claims":
        if re.search(r"假设|如果|假如", question) and re.search(
            r"我(?:昨晚|昨天|刚才)?(?:查?验|查了)(?:的是|了|过)?[0-9一二三四五六七八九十]+号", speech
        ):
            return True
        if re.search(r"(?:我会|我将|我能|我可以|先).{0,5}(?:查看|检查|查验|调取).{0,8}夜间(?:操作|行动|记录)", speech):
            return True
        return not re.search(
            r"核对|对照|比[较对]|先.{1,30}再|票型|时间线|报验|(?:让|请|听).{1,14}(?:说|报|解释)|验人顺序", speech
        )
    if kind == "recorded_vote":
        return not re.search(r"[0-9一二三四五六七八九十]+号", re.sub(r"^\d+号[，,：:]", "", speech))
    return False


def clarification(question, discussion):
    kind, _ = focus(question, discussion)
    if kind == "quoted_author":
        return f"能对上这句话的是{quote_author(question, discussion)}。先别把这笔账算到我头上。"
    if kind == "audio_only":
        return "我这里只看得到文字，听不到声音。拿这个猜他的心思，我不信。"
    if kind == "uncertain_stance":
        other = tentative_seat(question, discussion["prior_reply"]["text"])
        return f"我对{other}还留着疑问，这和认定身份差得远。"
    if kind == "missing_claim":
        return "你说的这句，我手里没有能对上的原话。先把当时那段找出来。"
    if kind == "missing_ballot":
        return "我手里缺这轮的票据。先查清楚，别把没找到记成弃票。"
    if kind == "followup":
        prior = discussion["prior_reply"]["text"]
        subject = _followup(question, prior)
        if _disputed_ballot(prior):
            return f"我想问{subject}，那张票到底是什么时候看见的？两次说法我对不上。"
        if re.search(r"改口|改了|不同|前后|矛盾", prior):
            return f"我想先听{subject}解释，前后两次说法为什么不一样？"
        return f"我先听{subject}。我想问的是，哪句公开发言让他有这个判断？"
    if kind == "conditional_vote":
        return "我会重新考虑，先看他的解释能不能和当时的发言对上。"
    if kind == "compare_claims":
        return "先让两人各自报查验顺序和理由，再对一遍之前的发言，看看谁临时换了说法。"
    return ""
