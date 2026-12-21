"""从当事人本轮亲口报票提取座号，供记忆和投前试算共用。"""

import re
from unicodedata import normalize

_NUMBERS = "一 二 三 四 五 六 七 八 九 十 十一 十二".split()
_SEATS = {name: i for i, name in enumerate(_NUMBERS, 1)}
_SEAT = r"\s*(\d{1,2}|[一二三四五六七八九十]{1,2})\s*号"
_CANCEL = re.compile(r"我(?:今天|这轮)?不再?投(?:给)?" + _SEAT + "了?")
_CALL = re.compile(
    r"^(?:今天|这轮)?我(?:今天|这轮)?(?:先|会|来|就|还是|也|决定|确定)?"
    r"(?:改投|改票给|投(?:票给|给|向)?|的?票给|归票|出)" + _SEAT
)
_UNCERTAIN = re.compile(r"听说|据说|如果|假如|要是|假设|昨天|刚才我|转述|说过|说[,:]|可能|万一")
_WITHDRAW = re.compile(r"^我(?:收回|撤回)(?:刚才|之前)?的?(?:票|投票|报票|归票)$")


def _seat(value: str) -> int | None:
    return int(value) if value.isdecimal() else _SEATS.get(value)


def vote_pledge(text: str, *, previous: int | None = None) -> int | None:
    """未表态沿用前一次报票，明确撤回才清除。省略 previous 时只提取当句。"""
    text = normalize("NFKC", text)
    if re.search(r'[“”「」"]', text):
        return previous
    calls = set()
    for sentence in re.split(r"[。!;\n]+|(?<=\?)", text):
        if _UNCERTAIN.search(sentence) or "?" in sentence:
            continue
        for clause in sentence.split(","):
            clause = clause.strip()
            if _WITHDRAW.fullmatch(clause):
                previous = None
                calls.clear()
            elif cancel := _CANCEL.fullmatch(clause):
                seat = _seat(cancel[1])
                if previous == seat:
                    previous = None
                calls.discard(seat)
            elif match := _CALL.fullmatch(clause):
                if "改投" in clause or "改票" in clause:
                    calls.clear()
                previous = None
                calls.add(_seat(match[1]))
    if not calls:
        return previous
    return next(iter(calls)) if len(calls) == 1 else None
