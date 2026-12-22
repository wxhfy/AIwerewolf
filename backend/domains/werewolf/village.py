"""Optional daytime coordination, scoped to one actor's legal information."""

from __future__ import annotations

from typing import Any

from backend.agent_harness.contracts import DecisionRequest
from backend.domains.werewolf.ballots import public_ballots

_REFUTED = "先前报验与公开翻牌冲突"
_PHASES = {
    "werewolf.talk": "DAY_SPEECH",
    "werewolf.sheriff_closing": "DAY_SHERIFF_CLOSING",
    "werewolf.vote": "DAY_VOTE",
}


def village_coordination(request: DecisionRequest, facts: list[dict[str, Any]]) -> dict[str, Any]:
    """Keep a direct check separate from public testimony, including a convincing bluff."""
    kind = request.decision_point.kind
    info = request.information_state
    obs = info.observation
    if (
        kind not in _PHASES
        or obs.get("phase") != _PHASES[kind]
        or request.domain_metadata.get("alignment") != "village"
    ):
        return {}
    actor = request.actor.actor_id
    roster = {
        p["id"]: p["seat"]
        for p in obs.get("players", [])
        if p.get("id") and type(p.get("alive")) is bool and type(p.get("seat")) is int
    }
    seats = {p["id"]: p["seat"] for p in obs.get("players", []) if p.get("id") in roster and p.get("alive")}
    if actor not in seats or len(set(roster.values())) != len(roster):
        return {}
    voting = kind == "werewolf.vote"
    legal = {o.parameters.get("target_id") for o in request.action_space.options} if voting else set(seats)
    memory = (info.private_memory or ({},))[0]
    if request.domain_metadata.get("role") == "Seer":
        checks = [
            fact
            for fact in facts
            if fact.get("kind") == "seer_result"
            and fact.get("target_id") in seats
            and fact["target_id"] != actor
            and fact["target_id"] in legal
            and type(fact.get("day")) is int
            and 0 < fact["day"] <= obs.get("day", 0)
            and fact.get("result") in {"wolf", "not_wolf"}
        ]
        if checks:
            # An earlier living wolf still matters at vote time. A free speech turn
            # can instead bring forward a new check the table has not yet heard.
            reported = {
                item["target_id"] for item in memory.get("public_seer_reports", ()) if item["speaker_id"] == actor
            }
            best = max(
                checks,
                key=lambda c: (
                    kind == "werewolf.talk" and c["target_id"] not in reported,
                    c["result"] == "wolf",
                    c["day"],
                ),
            )
            return {
                "own_check": {
                    "night": best["day"],
                    "target_seat": seats[best["target_id"]],
                    "result": "查杀" if best["result"] == "wolf" else "金水",
                },
                "move": (
                    "先核对亲验，仍在场的查杀最值得集中；金水应保护。再比较改票风险，自主选择。"
                    if voting
                    else "你可保留身份，也可亮明预言家。活查杀优先考虑公开。若报验，先说我是预言家、"
                    "第几夜验了几号、查杀或金水，再说你的理由或希望大家核实什么。别编造查验。"
                ),
            }

    reports = []
    declarations = memory.get("public_seer_reports", ())
    sole_seer = (
        request.domain_metadata.get("role") == "Seer"
        and (request.domain_metadata.get("role_configuration") or {}).get("Seer") == 1
    )
    for item in declarations:
        speaker, target = item["speaker_id"], item["target_id"]
        if speaker not in roster or speaker == actor or target not in seats:
            continue
        if voting and target not in legal and not (target == actor and speaker in legal):
            continue
        report = {
            "seq": item["seq"],
            "first_seq": item.get("first_seq", item["seq"]),
            "first_day": item.get("first_day"),
            "speaker_seat": roster[speaker],
            "speaker_alive": speaker in seats,
            "target_seat": seats[target],
            "claim": "查杀" if item["value"] == "wolf" else "金水",
        }
        if item.get("prior_reveal"):
            report["prior_reveal"] = (
                "先前报验与公开翻牌一致" if item["prior_reveal"] == "report_supported" else _REFUTED
            )
            report["reveal_seq"] = item["reveal_seq"]
        if sole_seer:
            report["caution"] = "全桌只有一名预言家，这与本人身份冲突。是否亮身份由你决定。"
        elif item["conflict"]:
            report["caution"] = "同一目标报验前后矛盾"
        elif target == actor and item["value"] == "wolf":
            report["caution"] = "与本人身份冲突"
        elif target == actor:
            report["caution"] = "给你金水不能自证"
        reports.append(report)
    disputes = memory.get("public_disputes") or {}
    review = [
        {
            "seat": seats[d["speaker_id"]],
            "seq": d["seq"],
            "reason": d["reason"],
            "check_conflict": d.get("check_conflict", False),
        }
        for d in disputes.get("leads", ())
        if d["speaker_id"] in seats and d["speaker_id"] in legal and d["speaker_id"] != actor
    ]
    if not reports:
        if not review:
            return {}
        return {"mode": "challenge", "review": review[:2], "move": _review_move(kind, review[0])}
    # A flattering claim about this seat does not displace an unresolved red.
    reports.sort(
        key=lambda r: (
            "caution" in r and (r["claim"] == "查杀" or r["target_seat"] != seats[actor]),
            r["claim"] == "查杀",
            r["seq"],
        ),
        reverse=True,
    )
    # Keep one report per claimant first. Repetition cannot crowd out a competing account.
    representatives = {r["speaker_seat"]: r for r in reversed(reports)}
    selected = [r for r in reports if representatives[r["speaker_seat"]] is r]
    selected.extend(r for r in reports if representatives[r["speaker_seat"]] is not r)
    reports = selected[:3]
    # A living rival's old target may have died. Keep the rival's declaration
    # in contention without reintroducing an ineligible target.
    speaker = reports[0]["speaker_seat"]
    rival = next((r["speaker_seat"] for r in reports if r["speaker_seat"] != speaker), None)
    if not rival:
        rival = next(
            (
                seats[d["speaker_id"]]
                for d in reversed(declarations)
                if d["speaker_id"] in seats and seats[d["speaker_id"]] not in (seats[actor], speaker)
            ),
            None,
        )
    if not rival and (request.domain_metadata.get("role_configuration") or {}).get("Seer") == 1:
        rival = next(
            (seats[pid] for pid in disputes.get("seer_claimants", ()) if pid in seats and seats[pid] != speaker),
            None,
        )
    disputed = next((r for r in review if r["seat"] == speaker), None)
    case = _followup(request, reports, roster, rival, disputed)
    if review:
        case["review"] = sorted(review, key=lambda r: r["seat"] != speaker)[:2]
        if not disputed and kind == "werewolf.vote":
            case["move"] += "同时比较 review 里其他人的疑点。"
    return case


def _review_move(kind, lead):
    seat = lead["seat"]
    if kind == "werewolf.talk":
        return f"可问{seat}号，{lead['reason']}，为何这么做？只追问这一点。"
    return f"{seat}号{lead['reason']}。先看解释是否成立，再决定是否集中怀疑他，不能据此认定身份。"


def _prior_votes(request: DecisionRequest, first: dict, roster: dict, day: int) -> tuple[str, str]:
    actor = roster[request.actor.actor_id]
    speaker, target = first["speaker_seat"], first["target_seat"]
    support, diversion = "", ""
    # One example is enough for a follow-up. Never use this round's unpublished
    # ballots, election endorsements, or runoffs with restricted targets.
    ballots = (e for e in public_ballots(request) if type(e.get("seq")) is int)
    for event in sorted(ballots, key=lambda e: e["seq"]):
        data = event.get("payload") or {}
        if (
            event.get("phase") != "DAY_VOTE"
            or type(event.get("day")) is not int
            or data.get("is_pk_vote")
            or data.get("badge_election")
            or event["seq"] <= first["first_seq"]
            or not first["first_day"] <= event["day"] < day
        ):
            continue
        voter = roster.get(data.get("voter_id"))
        destination = roster.get(data.get("target_id"))
        if not voter or not destination or voter in (actor, target) or voter == destination:
            continue
        fact = f"第{event['day']}天放逐首轮，{voter}号投给了{destination}号。"
        if voter == speaker and destination != target:
            diversion = fact
        elif voter != speaker and destination == target:
            support = fact
    return support, diversion


def _followup(
    request: DecisionRequest, reports: list[dict], roster: dict, rival: int | None, disputed: dict | None
) -> dict:
    """Distinguish a real prior ballot from an unenforced voting intention."""
    obs = request.information_state.observation
    day = obs.get("day") or 0
    actor = roster[request.actor.actor_id]
    first = reports[0]
    speaker, target = first["speaker_seat"], first["target_seat"]
    continued = type(first["first_day"]) is int and 0 < first["first_day"] < day
    red = first["claim"] == "查杀"
    support, diversion = _prior_votes(request, first, roster, day) if continued and red else ("", "")
    rules = obs.get("vote_rules") or {}
    pledge = None
    if red and not support and not rules.get("is_pk_vote"):
        if request.decision_point.kind == "werewolf.sheriff_closing":
            assumed = obs.get("public_pledges") or {}
        else:
            assumed = (obs.get("vote_preview") or {}).get("assumed", {})
        pledge = next(
            (v for v, t in assumed.items() if t == target and v not in {str(speaker), str(actor), str(target)}),
            None,
        )
        if pledge:
            support = f"{pledge}号今天报票给{target}号，尚未落票。"
    if disputed or rival or diversion or first.get("caution") or first.get("prior_reveal") == _REFUTED:
        mode = "challenge"
    elif not red:
        mode = "protect"
    elif support or first.get("prior_reveal"):
        mode = "concentrate"
    else:
        mode = "weigh"
    case = {"mode": mode, "continued": continued, "unverified_reports": reports}
    if diversion or support:
        case["public_evidence"] = [fact for fact in (diversion, support) if fact]
    move = f"{speaker}号报{target}号{first['claim']}。"
    if continued:
        move += f"第{first['first_day']}天的说法，今天仍要核实。"
    if rival:
        move += f"{speaker}号与{rival}号对跳，比较双方能被核实的反证。"
    if any(not r["speaker_alive"] for r in reports):
        move += "有报验者已出局，死亡不能证明身份。"
    if request.decision_point.kind in ("werewolf.vote", "werewolf.sheriff_closing"):
        if target == actor:
            move += "用本人身份辨伪，不可自投。"
        if mode == "challenge":
            move += "先解决矛盾，不能按人气跟票。只从合法目标里找最可疑的人。"
        elif mode == "protect":
            move += "金水暂缓放逐，先查其他嫌疑；若报验者不可信可另判。"
        elif mode == "concentrate":
            move += "报票未必兑现，也不能证明身份。" if pledge else "公开证据不保证身份。"
            move += f"若无更强反证，可考虑集中到{target}号，避免分票。"
        else:
            move += f"核实{target}号的说法。报验可信才考虑集中，别盲目跟票。"
        if request.decision_point.kind == "werewolf.sheriff_closing":
            move += "归票说清依据，有反证就解释，无证据别编。"
    elif not first["speaker_alive"]:
        if target == actor:
            move += "用自己的身份辨别说法，再找在场的人核对。"
        else:
            move += f"可问{target}号，他怎么看{speaker}号留下的说法？"
    elif diversion:
        move += f"问{speaker}号，报了{target}号查杀，为何放逐首轮却投了别人？"
    elif mode == "challenge":
        move += f"问{speaker}号，哪条独立证据能解释疑点？"
    elif (request.agent_profile.get("persona") or {}).get("courage") == "bold" and red:
        move += f"可直接问{target}号，有哪条公开记录能反驳{speaker}号的查杀？只核实一个疑点。"
    else:
        move += f"可问{speaker}号，为什么选{target}号查验？找一条独立线索核实，别把报验当事实。"
    if disputed:
        move += _review_move(request.decision_point.kind, disputed)
    return {**case, "move": move}


def vote_receipt(request: DecisionRequest, wire: dict, option_id: str) -> dict:
    """Audit a delivered case, never an unseen identity or a decision's motivation."""
    if (
        request.decision_point.kind != "werewolf.vote"
        or request.domain_metadata.get("role") == "Seer"
        or request.domain_metadata.get("alignment") != "village"
        or (request.information_state.observation.get("vote_rules") or {}).get("is_pk_vote")
    ):
        return {}
    case = wire["decision_context"]["current_task"]["decision_frame"].get("village")
    if not case or not case.get("unverified_reports"):
        return {}
    first = case["unverified_reports"][0]
    picked = next(
        (o.parameters.get("target_id") for o in request.action_space.options if o.option_id == option_id), None
    )
    seat = next((p["seat"] for p in request.information_state.observation["players"] if p["id"] == picked), None)
    if seat is None:
        return {}
    if seat == first["speaker_seat"]:
        choice = "claimant"
    elif seat == first["target_seat"]:
        choice = "accused" if first["claim"] == "查杀" else "cleared"
    else:
        choice = "other"
    return {"village_vote": {"mode": case["mode"], "continued": case["continued"], "choice": choice}}
