from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from backend.agent_memory.models import EvidenceEdge
from backend.agent_memory.models import SpeechClaim
from backend.domains.werewolf.pledges import vote_pledge

_CLAUSE_RE = re.compile(r"[.!;,\n。！；，]+|(?<=[?？])")
# 反问、假设和转述不能替发言人生成新的查验结论或投票承诺。
_NON_ASSERTION = re.compile(
    r"[?？]|[吗么呢]$|是否|如果|假如|要是|假设|听说|据说|声称|转述|说过|说我|说.{0,12}(?:查杀|金水)|"
    r"(?:不是|不算|并非)(?:查杀|金水)|\b(?:if|claims?|heard)\b|(?<!i )\bsaid\b",
    re.I,
)
_SEAT_NAMES = ("", "一", "二", "三", "四", "五", "六", "七", "八", "九", "十", "十一", "十二")
_SELF_CLAIM_RE = re.compile(
    r"(?:\u6211\u662f|\u6211\u8df3|\u6211\u8eab\u4efd(?:\u662f|:)|"
    r"(?:\u9884\u8a00\u5bb6|\u5973\u5deb|\u5b88\u536b|\u730e\u4eba|\u767d\u75f4|\u6751\u6c11|\u5e73\u6c11|\u767d\u72fc\u738b)\s*\u662f\u6211|"
    r"i am|i'm|claiming)",
    re.IGNORECASE,
)
_AS_ROLE_RE = re.compile(
    r"\bas\s+[^,;:\n]{1,40},?\s+(?:the\s+)?"
    r"(seer|witch|guard|hunter|idiot|villager|werewolf|white\s+wolf\s+king)\b",
    re.IGNORECASE,
)
_CHECK_RE = re.compile(
    r"查验|验了|验过|验出|验的|验到|查了|查杀|金水|divin|checked|inspect",
    re.IGNORECASE,
)
# "我验了5号，是查杀" is one declaration even with a comma before the result.
_SEER = r"我(?:是|跳)预言家[，、,:：。！!\s]*我?(?:昨晚|昨夜|首夜|第[一二三四五六七八九十\d]+夜)?我?"
_SEAT = r"\s*(?P<seat>\d{1,2}|[一二三四五六七八九十]{1,2})\s*[号號]"
_END = r"(?=[，,。！!；;]|$)"
_REPORT = re.compile(
    _SEER
    + r"(?P<verb>查验|查|验)?(?:了|过|出|到)?"
    + _SEAT
    + r"[，,\s]*(?:他|她|结果)?(?:是|为)?(?:我的|个)?"
    + r"(?P<result>查杀|金水|好人|不是狼(?:人)?|非狼人|狼人?)"
    + _END
)
_RESULT_FIRST = re.compile(_SEER + r"(?P<result>查杀|金水)" + _SEAT + _END)
_WOLF_RESULT_RE = re.compile(r"\u67e5\u6740|\u662f\u72fc|\u72fc\u4eba|wolf", re.IGNORECASE)
_VILLAGE_RESULT_RE = re.compile(
    r"\u4e0d(?:\u662f|\u50cf)?\u72fc|\u597d\u4eba|\u91d1\u6c34|not\s+(?:a\s+)?wolf|villager",
    re.IGNORECASE,
)
_SUSPICION_RE = re.compile(
    r"\u72fc\u4eba|\u662f\u72fc|\u50cf\u72fc|\u6000\u7591|\u8e29|\u60f3\u6295|\u8981\u51fa|\u5f52\u7968|\u5047|\u608d\u8df3|suspicious|fake|lying",
    re.IGNORECASE,
)
_SUPPORT_RE = re.compile(
    r"\u597d\u4eba|\u91d1\u6c34|\u76f8\u4fe1|\u8ba4\u597d|\u4fdd\u4e00\u4e0b|\u7ad9\u8fb9|\u53ef\u4fe1|\u4e0d\u662f\u72fc|villager|trust",
    re.IGNORECASE,
)
_NAMED_VOTE = re.compile(
    r"^(?:(?:今天|这轮)?我(?:今天|这轮)?(?:投给?|票给|改投)|i(?: will|’ll|'ll) vote (?:for )?)\s*(.+)$",
    re.IGNORECASE,
)
_DROP_VOTE = re.compile(r"^我(?:今天|这轮)?不(?:再)?投(?:给)?")
_RETRACTION_RE = re.compile(
    r"\u6539\u53e3|\u6536\u56de|\u64a4\u56de|\u4e4b\u524d.*\u9519|\u4e0d\u518d\u8ba4\u4e3a|retract|take back",
    re.IGNORECASE,
)

_ROLES = {
    "Seer": ("\u9884\u8a00\u5bb6", "\u9884\u8a00", "seer"),
    "Witch": ("\u5973\u5deb", "witch"),
    "Guard": ("\u5b88\u536b", "guard"),
    "Hunter": ("\u730e\u4eba", "hunter"),
    "Idiot": ("\u767d\u75f4", "idiot"),
    "Villager": ("\u6751\u6c11", "\u5e73\u6c11", "villager"),
    "Werewolf": ("\u72fc\u4eba", "werewolf"),
    "WhiteWolfKing": ("\u767d\u72fc\u738b", "white wolf king"),
}


def _declared_report(text: str) -> re.Match[str] | None:
    report = _REPORT.match(text)
    if report and not report["verb"] and report["result"] not in {"查杀", "金水"}:
        # A seer's bare "5号是狼" is still a read unless they explicitly report checking.
        return None
    report = report or _RESULT_FIRST.match(text)
    if report and not _CHECK_RE.search(text[report.end() :]):
        return report
    return None


def is_seer_report(claim: SpeechClaim) -> bool:
    return claim.kind == "check_claim" and bool(_declared_report(claim.evidence_text))


@dataclass(frozen=True)
class SpeechInterpretation:
    claims: tuple[SpeechClaim, ...]
    edges: tuple[EvidenceEdge, ...]


class SpeechInterpreter:
    """Extract conservative claims and stances from actor-visible speech."""

    def interpret(
        self,
        *,
        event_id: str,
        event_seq: int,
        speaker_id: str,
        speech: str,
        players: list[dict[str, Any]],
        existing_claims: list[SpeechClaim],
    ) -> SpeechInterpretation:
        if not speaker_id or not speech.strip():
            return SpeechInterpretation((), ())
        claims: list[SpeechClaim] = []

        def assertions(text: str) -> list[str]:
            return [
                item.strip()
                for item in _CLAUSE_RE.split(text)
                if item.strip() and not _NON_ASSERTION.search(item.strip())
            ]

        clauses = assertions(speech)

        self_claim_clause = next((clause for clause in clauses if _SELF_CLAIM_RE.search(clause)), "")
        role = self._role_in_text(self_claim_clause)
        as_role = _AS_ROLE_RE.search(speech)
        if role is None and as_role is not None and not _NON_ASSERTION.search(speech):
            role = self._role_in_text(as_role.group(0))
            self_claim_clause = as_role.group(0)
        if role:
            claims.append(
                self._claim(
                    event_id,
                    event_seq,
                    speaker_id,
                    "role_claim",
                    speaker_id,
                    role,
                    0.0,
                    0.85,
                    self_claim_clause,
                )
            )

        line = speech.strip()
        if role == "Seer" and (report := _declared_report(line)):
            # A nickname that looks like another player's seat cannot override the roster.
            seat = report["seat"]
            number = int(seat) if seat.isdecimal() else _SEAT_NAMES.index(seat) if seat in _SEAT_NAMES else None
            targets = [
                str(p["id"])
                for p in players
                if number and p.get("seat") == number and p.get("id") and p["id"] != speaker_id
            ]
            clauses = assertions(line[report.end() :])
            if len(targets) == 1:
                wolf = report["result"] in {"狼", "狼人", "查杀"}
                claims.append(
                    self._claim(
                        event_id,
                        event_seq,
                        speaker_id,
                        "check_claim",
                        targets[0],
                        "wolf" if wolf else "village",
                        1.0 if wolf else -1.0,
                        0.82,
                        report[0],
                    )
                )

        pledge = vote_pledge(speech)
        for clause in clauses:
            targets = self._targets(clause, players, exclude=speaker_id)
            if not targets and re.fullmatch(r"我(?:收回|撤回)(?:刚才|之前)?的?(?:票|投票|报票|归票)", clause):
                for prior in reversed(existing_claims):
                    if prior.speaker_id == speaker_id and prior.kind == "vote_commitment":
                        targets = [prior.target_id]
                        break
            if not targets:
                continue
            village_result = bool(_VILLAGE_RESULT_RE.search(clause))
            withdraw = _DROP_VOTE.match(clause)
            if withdraw and not any(
                prior.speaker_id == speaker_id and prior.kind == "vote_commitment" and prior.target_id in targets
                for prior in reversed(existing_claims)
            ):
                continue
            if withdraw or _RETRACTION_RE.search(clause):
                for target_id in targets:
                    claims.append(
                        self._claim(
                            event_id, event_seq, speaker_id, "retraction", target_id, "retracted", 0.0, 0.72, clause
                        )
                    )
                continue
            if len(targets) == 1 and _CHECK_RE.search(clause) and (village_result or _WOLF_RESULT_RE.search(clause)):
                value = "village" if village_result else "wolf"
                polarity = 1.0 if value == "wolf" else -1.0
                claims.append(
                    self._claim(
                        event_id, event_seq, speaker_id, "check_claim", targets[0], value, polarity, 0.82, clause
                    )
                )
            if len(targets) == 1:
                subject = next(player for player in players if str(player.get("id")) == targets[0])
                named = _NAMED_VOTE.fullmatch(clause)
                if (pledge and pledge == subject.get("seat") and vote_pledge(clause) == pledge) or (
                    named and named[1] in {subject.get("name"), targets[0]} and not named[1].isdecimal()
                ):
                    claims.append(
                        self._claim(
                            event_id, event_seq, speaker_id, "vote_commitment", targets[0], "vote", 0.45, 0.75, clause
                        )
                    )
            if _SUSPICION_RE.search(clause) and not _CHECK_RE.search(clause) and not village_result:
                for target_id in targets:
                    claims.append(
                        self._claim(
                            event_id, event_seq, speaker_id, "stance", target_id, "suspicious", 0.7, 0.62, clause
                        )
                    )
            if (_SUPPORT_RE.search(clause) or village_result) and not _CHECK_RE.search(clause):
                for target_id in targets:
                    claims.append(
                        self._claim(event_id, event_seq, speaker_id, "stance", target_id, "trusted", -0.55, 0.6, clause)
                    )

        for prior, current in self._contradictions(existing_claims, claims):
            prior.contradicted = True
            current.contradicted = True
            claims.append(
                self._claim(
                    event_id,
                    event_seq,
                    speaker_id,
                    "contradiction",
                    speaker_id,
                    f"{prior.kind}:{prior.value}->{current.value}",
                    0.9,
                    min(prior.confidence, current.confidence),
                    current.evidence_text,
                )
            )

        self._mark_retracted_claims(existing_claims, claims)

        edges = tuple(
            EvidenceEdge(
                edge_id=f"{claim.claim_id}:edge:{index}",
                event_seq=event_seq,
                source_player_id=speaker_id,
                target_player_id=claim.target_id,
                relation=claim.kind,
                weight=claim.polarity,
                confidence=claim.confidence,
                evidence_text=claim.evidence_text[:500],
            )
            for index, claim in enumerate(claims)
            if claim.target_id
        )
        return SpeechInterpretation(tuple(claims), edges)

    @staticmethod
    def _claim(
        event_id: str,
        seq: int,
        speaker_id: str,
        kind: str,
        target_id: str | None,
        value: str,
        polarity: float,
        confidence: float,
        evidence: str,
    ) -> SpeechClaim:
        suffix = f"{kind}:{target_id or speaker_id}:{value}"
        return SpeechClaim(
            claim_id=f"{event_id}:{suffix}",
            event_seq=seq,
            speaker_id=speaker_id,
            kind=kind,
            target_id=target_id,
            value=value,
            polarity=polarity,
            confidence=confidence,
            evidence_text=evidence[:500],
        )

    @staticmethod
    def _role_in_text(text: str) -> str | None:
        lowered = text.lower()
        for role, aliases in _ROLES.items():
            if any(alias.lower() in lowered for alias in aliases):
                return role
        return None

    @staticmethod
    def _targets(text: str, players: list[dict[str, Any]], *, exclude: str) -> list[str]:
        targets: list[str] = []
        lowered = text.lower()
        for player in players:
            player_id = str(player.get("id") or "")
            if not player_id or player_id == exclude:
                continue
            name = str(player.get("name") or "").strip()
            seat = player.get("seat") or player.get("seat_no")
            # 数字 ID 与座号不一定相等。只从带单位的座号、完整昵称或独立的非数字 ID 辨认。
            matched = any(
                label and not label.isdecimal() and re.search(rf"(?<![a-z0-9]){re.escape(label)}(?![a-z0-9])", lowered)
                for label in (name.lower(), player_id.lower())
            )
            if seat is not None:
                n = int(seat)
                alias = f"|{_SEAT_NAMES[n]}" if 0 < n < len(_SEAT_NAMES) else ""
                matched = matched or bool(re.search(rf"(?<![\d一二三四五六七八九十])(?:{n}{alias})\s*[号號座位]", text))
            if matched and player_id not in targets:
                targets.append(player_id)
        return targets

    @staticmethod
    def _contradictions(
        existing: list[SpeechClaim],
        current: list[SpeechClaim],
    ) -> list[tuple[SpeechClaim, SpeechClaim]]:
        contradictions: list[tuple[SpeechClaim, SpeechClaim]] = []
        for claim in current:
            for prior in reversed(existing):
                if prior.speaker_id != claim.speaker_id or prior.contradicted or prior.retracted:
                    continue
                if (
                    claim.kind == prior.kind == "check_claim"
                    and claim.target_id == prior.target_id
                    and claim.value != prior.value
                    and is_seer_report(prior)
                    and is_seer_report(claim)
                ):
                    contradictions.append((prior, claim))
                    break
                if claim.kind == prior.kind == "role_claim" and claim.value != prior.value:
                    contradictions.append((prior, claim))
                    break
                if (
                    claim.kind == prior.kind == "stance"
                    and claim.target_id == prior.target_id
                    and claim.polarity * prior.polarity < 0
                ):
                    contradictions.append((prior, claim))
                    break
        return contradictions

    @staticmethod
    def _mark_retracted_claims(existing: list[SpeechClaim], current: list[SpeechClaim]) -> None:
        for retraction in (claim for claim in current if claim.kind == "retraction"):
            for prior in reversed(existing):
                if prior.speaker_id != retraction.speaker_id or prior.retracted:
                    continue
                if prior.target_id != retraction.target_id:
                    continue
                if prior.kind != "vote_commitment" and (
                    "票" in retraction.evidence_text or _DROP_VOTE.match(retraction.evidence_text)
                ):
                    continue
                if prior.kind in {"stance", "vote_commitment", "check_claim"}:
                    if _CHECK_RE.search(retraction.evidence_text) and prior.kind != "check_claim":
                        continue
                    prior.retracted = True
                    if prior.kind != "check_claim":
                        break
